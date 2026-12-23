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

    def _ctx(self) -> tuple[str, str, str]:
        st = self.store.get_settings()
        kind = str(st.get("media_server_type") or "emby").strip().lower()
        url = str(st.get("media_server_url") or "").strip().rstrip("/")
        key = str(st.get("media_server_api_key") or "").strip()
        return kind, url, key

    def is_configured(self) -> bool:
        _, url, key = self._ctx()
        return bool(url and key)

    def _get(self, path: str, params: dict[str, Any] | None = None, timeout: int = 12) -> Any:
        kind, base_url, api_key = self._ctx()
        if not base_url or not api_key:
            raise MediaServerError("未配置媒体服务器地址或 API KEY")
        prefix = "/emby" if (kind == "emby" and not base_url.endswith("/emby")) else ""
        full_url = f"{base_url}{prefix}{path}"
        if params:
            q = urllib.parse.urlencode([(k, v) for k, v in params.items() if v is not None and v != ""])
            if q:
                full_url = f"{full_url}?{q}"

        headers = {
            "X-Emby-Token": api_key,
            "X-MediaBrowser-Token": api_key,
            "Accept": "application/json",
        }
        req = urllib.request.Request(full_url, headers=headers, method="GET")
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise MediaServerError("媒体服务器 API KEY 无效 (HTTP 401)")
            # Jellyfin / some Emby setups expose root without /emby prefix
            if e.code == 404 and prefix:
                alt_url = f"{base_url}{path}"
                if params:
                    q = urllib.parse.urlencode([(k, v) for k, v in params.items() if v is not None and v != ""])
                    if q:
                        alt_url = f"{alt_url}?{q}"
                alt_req = urllib.request.Request(alt_url, headers=headers, method="GET")
                with self._opener.open(alt_req, timeout=timeout) as resp2:
                    return json.loads(resp2.read().decode("utf-8", errors="replace"))
            raise MediaServerError(f"媒体服务器 HTTP {e.code}: {e.reason}")
        except Exception as e:
            raise MediaServerError(f"连接媒体服务器失败: {e}")

    def test_connection(self) -> dict[str, Any]:
        kind, _, _ = self._ctx()
        info = self._get("/System/Info", timeout=10)
        counts = {}
        try:
            counts = self._get("/Items/Counts", timeout=10) or {}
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
            "message": f"{kind.upper()} {name} v{ver} 连通正常（电影 {m_cnt} / 剧集 {s_cnt} / 集数 {e_cnt}）",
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
