# -*- coding: utf-8 -*-
"""Unified Emby & Jellyfin REST API client for library presence & episode completeness checks."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from app.db import DataStore


class MediaServerError(RuntimeError):
    pass


def _norm_title(s: str) -> str:
    return re.sub(r"[\s\-_·:：!！?？.,，。'\"「」『』【】\[\]()（）]+", "", (s or "").lower())


class MediaServerClient:
    """Connects to Emby or Jellyfin via standard REST API (X-Emby-Token)."""

    def __init__(self, store: DataStore):
        self.store = store
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._lib_cache: tuple[float, dict[str, Any]] | None = None
        self._libraries_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._inv_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._inv_count_cache: dict[str, tuple[float, int]] = {}

    def _ctx(self, override: dict[str, Any] | None = None) -> tuple[str, str, str]:
        st = self.store.get_settings()
        kind = str(st.get("media_server_type") or "emby").strip().lower()
        url = str(st.get("media_server_url") or "").strip().rstrip("/")
        key = str(st.get("media_server_api_key") or "").strip()
        if override:
            if override.get("media_server_type") is not None:
                kind = str(override.get("media_server_type") or "emby").strip().lower()
            if override.get("media_server_url") is not None:
                url = str(override.get("media_server_url") or "").strip().rstrip("/")
            if override.get("media_server_api_key") is not None:
                key = str(override.get("media_server_api_key") or "").strip()
        return kind, url, key

    def is_configured(self, override: dict[str, Any] | None = None) -> bool:
        _, url, key = self._ctx(override)
        return bool(url and key)

    @staticmethod
    def _build_url(base_url: str, prefix: str, path: str, params: dict[str, Any] | None) -> str:
        full_url = f"{base_url}{prefix}{path}"
        if params:
            q = urllib.parse.urlencode([(k, v) for k, v in params.items() if v is not None and v != ""])
            if q:
                full_url = f"{full_url}?{q}"
        return full_url

    def _raw_request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        timeout: int = 12,
        override: dict[str, Any] | None = None,
        accept: str = "application/json",
    ) -> tuple[bytes, str]:
        kind, base_url, api_key = self._ctx(override)
        if not base_url or not api_key:
            raise MediaServerError("未配置媒体服务器地址或 API KEY")
        prefix = "/emby" if (kind == "emby" and not base_url.endswith("/emby")) else ""
        headers = {
            "X-Emby-Token": api_key,
            "X-MediaBrowser-Token": api_key,
            "Accept": accept,
        }

        def _once(url: str) -> tuple[bytes, str]:
            req = urllib.request.Request(
                url,
                data=b"" if method == "POST" else None,
                headers=headers,
                method=method,
            )
            with self._opener.open(req, timeout=timeout) as resp:
                ctype = ""
                try:
                    ctype = str(resp.headers.get("Content-Type") or "")
                except Exception:
                    ctype = ""
                return resp.read(), ctype

        try:
            full_url = self._build_url(base_url, prefix, path, params)
            return _once(full_url)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise MediaServerError("媒体服务器 API KEY 无效 (HTTP 401)")
            # Jellyfin / some Emby setups expose root without /emby prefix
            if e.code == 404 and prefix:
                alt_url = self._build_url(base_url, "", path, params)
                try:
                    return _once(alt_url)
                except urllib.error.HTTPError as e2:
                    if e2.code == 401:
                        raise MediaServerError("媒体服务器 API KEY 无效 (HTTP 401)")
                    raise MediaServerError(f"媒体服务器 HTTP {e2.code}: {e2.reason}")
                except Exception as e2:
                    raise MediaServerError(f"连接媒体服务器失败: {e2}")
            raise MediaServerError(f"媒体服务器 HTTP {e.code}: {e.reason}")
        except MediaServerError:
            raise
        except Exception as e:
            raise MediaServerError(f"连接媒体服务器失败: {e}")

    def _get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        timeout: int = 12,
        override: dict[str, Any] | None = None,
    ) -> Any:
        raw, _ = self._raw_request("GET", path, params, timeout, override)
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8", errors="replace"))
        except Exception as e:
            raise MediaServerError(f"媒体服务器返回异常数据: {e}")

    def _post(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        timeout: int = 12,
        override: dict[str, Any] | None = None,
    ) -> Any:
        raw, _ = self._raw_request("POST", path, params, timeout, override)
        if not raw:
            return {}
        text = raw.decode("utf-8", errors="replace").strip()
        if not text:
            return {}
        try:
            return json.loads(text)
        except Exception:
            return {}

    def test_connection(self, *, override: dict[str, Any] | None = None) -> dict[str, Any]:
        kind, _, _ = self._ctx(override)
        info = self._get("/System/Info", timeout=10, override=override)
        counts = {}
        try:
            counts = self._get("/Items/Counts", timeout=10, override=override) or {}
        except Exception:
            pass
        name = str(info.get("ServerName") or kind.upper())
        ver = str(info.get("Version") or "")
        m_cnt = int(counts.get("MovieCount") or 0)
        s_cnt = int(counts.get("SeriesCount") or 0)
        e_cnt = int(counts.get("EpisodeCount") or 0)
        return {
            "ok": True,
            "server_name": name,
            "version": ver,
            "counts": {"movies": m_cnt, "series": s_cnt, "episodes": e_cnt},
            "message": f"{kind.upper()} {name} V{ver} 连通正常（电影 {m_cnt} / 剧集 {s_cnt} / 集数 {e_cnt}）",
        }

    def fetch_library_index(self, *, force: bool = False) -> dict[str, Any]:
        """Fetch Movies & Series index from Emby/Jellyfin (cached 90s)."""
        now = time.monotonic()
        if not force and self._lib_cache and (now - self._lib_cache[0]) < 90:
            return self._lib_cache[1]

        movies_resp = self._get(
            "/Items",
            {
                "Recursive": "true",
                "IncludeItemTypes": "Movie",
                "Fields": "ProviderIds,OriginalTitle,ProductionYear,Path",
                "Limit": 5000,
            },
            timeout=15,
        )
        series_resp = self._get(
            "/Items",
            {
                "Recursive": "true",
                "IncludeItemTypes": "Series",
                "Fields": "ProviderIds,OriginalTitle,ProductionYear,Path",
                "Limit": 5000,
            },
            timeout=15,
        )

        movies = movies_resp.get("Items") if isinstance(movies_resp, dict) else []
        series = series_resp.get("Items") if isinstance(series_resp, dict) else []

        index: dict[str, Any] = {
            "movies_by_tmdb": {},
            "movies_by_title": {},
            "series_by_tmdb": {},
            "series_by_bgm": {},
            "series_by_title": {},
        }

        for it in movies or []:
            if not isinstance(it, dict):
                continue
            pids = {k.lower(): str(v).strip() for k, v in (it.get("ProviderIds") or {}).items() if v}
            if pids.get("tmdb"):
                index["movies_by_tmdb"][pids["tmdb"]] = it
            for nm in (it.get("Name"), it.get("OriginalTitle")):
                nt = _norm_title(str(nm or ""))
                if nt:
                    index["movies_by_title"][nt] = it

        for it in series or []:
            if not isinstance(it, dict):
                continue
            pids = {k.lower(): str(v).strip() for k, v in (it.get("ProviderIds") or {}).items() if v}
            if pids.get("tmdb"):
                index["series_by_tmdb"][pids["tmdb"]] = it
            if pids.get("bangumi"):
                index["series_by_bgm"][pids["bangumi"]] = it
            for nm in (it.get("Name"), it.get("OriginalTitle")):
                nt = _norm_title(str(nm or ""))
                if nt:
                    index["series_by_title"][nt] = it

        self._lib_cache = (now, index)
        return index

    def list_libraries(
        self,
        *,
        force: bool = False,
        override: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """List media libraries (VirtualFolders with MediaFolders fallback), cached 60s for saved settings."""
        if override is None and not force and self._libraries_cache:
            ts, cached = self._libraries_cache
            if (time.monotonic() - ts) < 60:
                return cached

        def _normalize(entries: Any, id_key: str) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for it in entries or []:
                if not isinstance(it, dict):
                    continue
                item_id = str(it.get(id_key) or it.get("Id") or it.get("ItemId") or "").strip()
                if not item_id:
                    continue
                raw_locs = it.get("Locations") or []
                if not isinstance(raw_locs, list):
                    raw_locs = [raw_locs]
                out.append(
                    {
                        "id": item_id,
                        "name": str(it.get("Name") or ""),
                        "collection_type": str(it.get("CollectionType") or ""),
                        "locations": [str(x) for x in raw_locs if x],
                    }
                )
            return out

        rows: list[dict[str, Any]] = []
        try:
            vf = self._get("/Library/VirtualFolders", timeout=12, override=override)
            if isinstance(vf, list):
                entries = vf
            elif isinstance(vf, dict):
                entries = vf.get("Items") or []
            else:
                entries = []
            rows = _normalize(entries, "ItemId")
        except Exception:
            rows = []

        if not rows:
            mf = self._get("/Library/MediaFolders", timeout=12, override=override)
            if isinstance(mf, dict):
                entries = mf.get("Items") or []
            elif isinstance(mf, list):
                entries = mf
            else:
                entries = []
            rows = _normalize(entries, "Id")

        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for row in rows:
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            out.append(row)
        if override is None:
            self._libraries_cache = (time.monotonic(), out)
        return out

    def trigger_library_refresh(self) -> dict[str, Any]:
        self._post("/Library/Refresh", timeout=12)
        self._lib_cache = None
        self._libraries_cache = None
        self._inv_cache.clear()
        self._inv_count_cache.clear()
        return {"ok": True}

    def fetch_item_image(self, item_id: str, *, max_width: int = 360) -> tuple[bytes, str]:
        iid = str(item_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", iid):
            raise ValueError("无效的媒体条目编号")
        try:
            mw = max(64, min(1200, int(max_width or 360)))
        except (TypeError, ValueError):
            mw = 360
        raw, ctype = self._raw_request(
            "GET",
            f"/Items/{iid}/Images/Primary",
            {"maxWidth": str(mw), "quality": "85"},
            timeout=15,
            accept="image/*,*/*;q=0.8",
        )
        if not raw:
            raise MediaServerError("媒体服务器未返回海报图片")
        ct = (ctype or "").split(";")[0].strip() or "image/jpeg"
        return raw, ct

    @staticmethod
    def _safe_int(value: Any, default: int = 0) -> int:
        try:
            if isinstance(value, bool):
                return int(value)
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _safe_float(value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def _normalize_inventory_item(self, it: dict[str, Any]) -> dict[str, Any]:
        item_id = str(it.get("Id") or "").strip()
        pids: dict[str, str] = {}
        raw_pids = it.get("ProviderIds")
        if isinstance(raw_pids, dict):
            for k, v in raw_pids.items():
                if v is None:
                    continue
                sv = str(v).strip()
                if sv:
                    pids[str(k).lower()] = sv
        image_tags = it.get("ImageTags")
        has_poster = bool(isinstance(image_tags, dict) and image_tags.get("Primary"))
        rating = round(self._safe_float(it.get("CommunityRating"), 0.0), 1)
        episode_count = self._safe_int(it.get("RecursiveItemCount") or it.get("ChildCount") or 0, 0)
        return {
            "id": item_id,
            "name": str(it.get("Name") or ""),
            "original_title": str(it.get("OriginalTitle") or ""),
            "item_type": str(it.get("Type") or ""),
            "year": str(it.get("ProductionYear") or ""),
            "rating": rating,
            "tmdb_id": pids.get("tmdb", ""),
            "bgm_id": pids.get("bangumi", ""),
            "imdb_id": pids.get("imdb", ""),
            "path": str(it.get("Path") or ""),
            "overview": str(it.get("Overview") or ""),
            "date_created": str(it.get("DateCreated") or ""),
            "episode_count": episode_count,
            "has_poster": has_poster,
            "poster_url": f"/api/media-server/image/{item_id}" if (has_poster and item_id) else "",
        }

    def get_channel_inventory_count(self, media_type: str) -> int | None:
        """Fast cached count of items in the bound Emby/Jellyfin library for channel KPI display."""
        mt = str(media_type or "").strip().lower()
        if mt not in ("movie", "tv", "anime"):
            return None
        st = self.store.get_settings()
        if not bool(st.get("inventory_monitor_enabled", True)) or not self.is_configured():
            return None
        library_id = str(st.get(f"emby_lib_{mt}") or "").strip()
        if not library_id:
            return None
        now = time.monotonic()
        cached_inv = self._inv_cache.get(library_id)
        if cached_inv and (now - cached_inv[0]) < 60:
            return len(cached_inv[1])
        cached_cnt = self._inv_count_cache.get(library_id)
        if cached_cnt and (now - cached_cnt[0]) < 60:
            return cached_cnt[1]
        try:
            resp = self._get(
                "/Items",
                {
                    "ParentId": library_id,
                    "Recursive": "true",
                    "IncludeItemTypes": "Movie,Series",
                    "Limit": "0",
                },
                timeout=4,
            )
            if isinstance(resp, dict) and resp.get("TotalRecordCount") is not None:
                cnt = int(resp["TotalRecordCount"])
                self._inv_count_cache[library_id] = (time.monotonic(), cnt)
                return cnt
        except Exception:
            pass
        return None

    def fetch_channel_inventory(
        self,
        media_type: str,
        *,
        q: str = "",
        sort: str = "date_desc",
        page: int = 1,
        page_size: int = 30,
        force: bool = False,
    ) -> dict[str, Any]:
        mt = str(media_type or "").strip().lower()
        if mt not in ("movie", "tv", "anime"):
            raise ValueError("不支持的媒体频道")
        st = self.store.get_settings()
        enabled = bool(st.get("inventory_monitor_enabled", True))
        lib_key = f"emby_lib_{mt}"
        library_id = str(st.get(lib_key) or "").strip()
        try:
            ps = int(page_size)
        except (TypeError, ValueError):
            ps = 30
        ps = max(1, min(100, ps))

        if not enabled:
            return {
                "enabled": False,
                "configured": self.is_configured(),
                "library_id": library_id,
                "library_name": "",
                "items": [],
                "total": 0,
                "page": 1,
                "page_size": ps,
                "total_pages": 1,
                "message": "库存监控未开启，请在系统设置中开启。",
            }
        if not self.is_configured():
            return {
                "enabled": True,
                "configured": False,
                "library_id": library_id,
                "library_name": "",
                "items": [],
                "total": 0,
                "page": 1,
                "page_size": ps,
                "total_pages": 1,
                "message": "尚未配置 EMBY / JELLYFIN 地址或密钥。",
            }
        if not library_id:
            return {
                "enabled": True,
                "configured": True,
                "library_id": "",
                "library_name": "",
                "items": [],
                "total": 0,
                "page": 1,
                "page_size": ps,
                "total_pages": 1,
                "message": "尚未在系统设置中为该频道绑定媒体库。",
            }

        library_name = ""
        try:
            for lib in self.list_libraries(force=force):
                if str(lib.get("id") or "") == library_id:
                    library_name = str(lib.get("name") or "")
                    break
        except Exception:
            library_name = ""

        now = time.monotonic()
        all_items: list[dict[str, Any]] | None = None
        if not force and library_id in self._inv_cache:
            ts, cached_rows = self._inv_cache[library_id]
            if (now - ts) < 60:
                all_items = cached_rows
        if all_items is None:
            resp = self._get(
                "/Items",
                {
                    "ParentId": library_id,
                    "Recursive": "true",
                    "IncludeItemTypes": "Movie,Series",
                    "Fields": "ProviderIds,OriginalTitle,ProductionYear,Path,Overview,CommunityRating,DateCreated,ChildCount,RecursiveItemCount",
                    "Limit": "5000",
                },
                timeout=15,
            )
            raw_items = resp.get("Items") if isinstance(resp, dict) else []
            all_items = []
            for it in raw_items or []:
                if isinstance(it, dict):
                    all_items.append(self._normalize_inventory_item(it))
            self._inv_cache[library_id] = (time.monotonic(), all_items)

        needle = str(q or "").strip().lower()
        filtered: list[dict[str, Any]] = []
        for it in all_items:
            if needle:
                hay = " ".join(
                    [
                        it["name"],
                        it["original_title"],
                        it["path"],
                        it["tmdb_id"],
                        it["bgm_id"],
                        it["year"],
                    ]
                ).lower()
                if needle not in hay:
                    continue
            filtered.append(it)

        sort_key = str(sort or "date_desc").strip().lower()
        if sort_key == "year_desc":
            filtered.sort(
                key=lambda r: (self._safe_int(r.get("year"), 0), r.get("date_created") or ""),
                reverse=True,
            )
        elif sort_key == "rating_desc":
            filtered.sort(
                key=lambda r: (float(r.get("rating") or 0.0), r.get("date_created") or ""),
                reverse=True,
            )
        elif sort_key == "title_asc":
            filtered.sort(key=lambda r: str(r.get("name") or "").lower())
        else:
            filtered.sort(key=lambda r: r.get("date_created") or "", reverse=True)

        try:
            page_num = int(page)
        except (TypeError, ValueError):
            page_num = 1
        page_num = max(1, page_num)
        total = len(filtered)
        total_pages = max(1, (total + ps - 1) // ps)
        if page_num > total_pages:
            page_num = total_pages
        start = (page_num - 1) * ps
        page_items = filtered[start : start + ps]

        return {
            "enabled": True,
            "configured": True,
            "library_id": library_id,
            "library_name": library_name,
            "items": page_items,
            "total": total,
            "total_all": len(all_items),
            "page": page_num,
            "page_size": ps,
            "total_pages": total_pages,
            "message": "",
        }

    def _match_series(self, index: dict[str, Any], sub: dict[str, Any]) -> dict[str, Any] | None:
        tmdb_id = str(sub.get("tmdb_id") or "").strip()
        bgm_id = str(sub.get("bgm_id") or "").strip()
        if tmdb_id and tmdb_id in index["series_by_tmdb"]:
            return index["series_by_tmdb"][tmdb_id]
        if bgm_id and bgm_id in index["series_by_bgm"]:
            return index["series_by_bgm"][bgm_id]
        for raw_t in (sub.get("title"), sub.get("original_title")):
            nt = _norm_title(str(raw_t or ""))
            if not nt:
                continue
            if nt in index["series_by_title"]:
                return index["series_by_title"][nt]
            # Strip trailing season marker like 第2期 / Season 2
            nt_base = re.sub(r"(第[一二三四五六七八九十0-9]+[季期部]|season\d+|s\d{1,2})$", "", nt, flags=re.I)
            if nt_base and nt_base in index["series_by_title"]:
                return index["series_by_title"][nt_base]
        return None

    def _match_movie(self, index: dict[str, Any], sub: dict[str, Any]) -> dict[str, Any] | None:
        tmdb_id = str(sub.get("tmdb_id") or "").strip()
        if tmdb_id and tmdb_id in index["movies_by_tmdb"]:
            return index["movies_by_tmdb"][tmdb_id]
        for raw_t in (sub.get("title"), sub.get("original_title")):
            nt = _norm_title(str(raw_t or ""))
            if nt and nt in index["movies_by_title"]:
                return index["movies_by_title"][nt]
        return None

    def get_series_season_episodes(self, series_id: str, season_num: int) -> list[int]:
        """Return sorted list of episode numbers present in Emby/Jellyfin for the given season."""
        # Omit Season query param because Emby flat-folder series return empty when Season param is sent;
        # filter reliably by ParentIndexNumber locally instead.
        resp = self._get(
            f"/Shows/{series_id}/Episodes",
            {"Fields": "IndexNumber,ParentIndexNumber"},
            timeout=12,
        )
        items = resp.get("Items") if isinstance(resp, dict) else []
        eps: set[int] = set()
        for ep in items or []:
            if not isinstance(ep, dict):
                continue
            s_idx = ep.get("ParentIndexNumber")
            e_idx = ep.get("IndexNumber")
            if s_idx is not None and int(s_idx) != int(season_num):
                continue
            if e_idx is not None and int(e_idx) > 0:
                eps.add(int(e_idx))
        return sorted(eps)

    def inspect_subscription(
        self,
        sub: dict[str, Any],
        index: dict[str, Any] | None = None,
        *,
        aired_episodes: int = 0,
    ) -> dict[str, Any]:
        """Inspect Emby/Jellyfin library completeness for a single subscription, aligned to Bangumi single-season numbering."""
        if not self.is_configured():
            return {
                "configured": False,
                "in_library": False,
                "complete": False,
                "caught_up": False,
                "episode_count": 0,
                "episodes": [],
                "missing": [],
                "summary": "",
            }

        idx = index or self.fetch_library_index()
        mt = str(sub.get("media_type") or "").lower()
        ak = str(sub.get("anime_kind") or "").lower()
        is_film = mt == "movie" or (mt == "anime" and ak == "movie")

        if is_film:
            hit = self._match_movie(idx, sub)
            if hit:
                return {
                    "configured": True,
                    "in_library": True,
                    "complete": True,
                    "caught_up": True,
                    "item_id": str(hit.get("Id") or ""),
                    "episode_count": 1,
                    "episodes": [1],
                    "missing": [],
                    "summary": "库内已收录",
                }
            return {
                "configured": True,
                "in_library": False,
                "complete": False,
                "caught_up": False,
                "item_id": "",
                "episode_count": 0,
                "episodes": [],
                "missing": [1],
                "summary": "库内未收录",
            }

        hit = self._match_series(idx, sub)
        target_season = 0 if ak == "ova" else max(1, int(sub.get("season") or 1))
        total = int(sub.get("total_episodes") or 0)
        if not hit:
            return {
                "configured": True,
                "in_library": False,
                "complete": False,
                "caught_up": False,
                "item_id": "",
                "episode_count": 0,
                "episodes": [],
                "missing": list(range(1, (min(total, aired_episodes) if aired_episodes > 0 else total) + 1)) if total > 0 else [],
                "summary": "库内未收录",
            }

        sid = str(hit.get("Id") or "")
        eps = self.get_series_season_episodes(sid, target_season)
        bgm_id = str(sub.get("bgm_id") or "").strip()

        # Align Emby season/episode numbers with Bangumi single-season numbering (1..total)
        if not eps and target_season > 1:
            s1_eps = self.get_series_season_episodes(sid, 1)
            hit_bgm = str((hit.get("ProviderIds") or {}).get("Bangumi") or "").strip()
            if bgm_id and hit_bgm == bgm_id:
                eps = s1_eps
            elif s1_eps and total > 0 and max(s1_eps) > total:
                # Emby merged multi-cour/multi-season into Season 1 (e.g. E13..E24 -> align to Bangumi E01..E12)
                start_ep = (target_season - 1) * total + 1
                end_ep = target_season * total
                sliced = [e - start_ep + 1 for e in s1_eps if start_ep <= e <= end_ep]
                if sliced:
                    eps = sliced

        # If Emby stored absolute episode numbers inside the season folder (e.g. 13..24 for a 12-ep Bangumi season)
        if eps and total > 0 and min(eps) > total:
            base_offset = min(eps) - 1
            eps = [e - base_offset for e in eps if 1 <= (e - base_offset) <= total]

        ep_set = set(eps)
        caught_up = False
        if total > 0:
            check_limit = min(total, int(aired_episodes)) if int(aired_episodes or 0) > 0 else total
            complete = all(e in ep_set for e in range(1, total + 1))
            missing = [e for e in range(1, check_limit + 1) if e not in ep_set]
            caught_up = (not complete) and (len(missing) == 0) and (len(eps) >= check_limit > 0)
            if complete:
                summary = f"库内齐全 ({len(eps)}/{total})"
            elif caught_up:
                summary = f"追平进度 ({len(eps)}/{total})"
            elif not eps:
                summary = "库内暂无本季"
            else:
                miss_preview = ", ".join(f"E{m:02d}" for m in missing[:4])
                if len(missing) > 4:
                    miss_preview += f" 等{len(missing)}集"
                summary = f"库内 {len(eps)}/{total} · 缺 {miss_preview}"
        else:
            missing = []
            complete = False
            summary = f"库内已收 {len(eps)} 集" if eps else "库内暂无本季"

        return {
            "configured": True,
            "in_library": len(eps) > 0,
            "complete": complete,
            "caught_up": caught_up,
            "item_id": sid,
            "episode_count": len(eps),
            "episodes": eps,
            "missing": missing,
            "aired_episodes": int(aired_episodes or 0),
            "summary": summary,
        }
