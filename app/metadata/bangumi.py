# -*- coding: utf-8 -*-
"""Bangumi API v0 client for Anime discovery, region/date sorting, rankings, seasonal calendar, and episode sync."""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from app.core.http_client import http_request
from app.db import DataStore
from app.organizer.parser import extract_explicit_season

BGM_API_BASE = "https://api.bgm.tv"
BGM_UA = "hyperaster/cinema-core (https://github.com/hyperaster/cinema-core)"

ANIME_TAGS = [
    {"id": "", "name": "全部标签"},
    {"id": "科幻", "name": "科幻"},
    {"id": "奇幻", "name": "奇幻"},
    {"id": "喜剧", "name": "喜剧"},
    {"id": "恋爱", "name": "恋爱"},
    {"id": "日常", "name": "日常"},
    {"id": "悬疑", "name": "悬疑"},
    {"id": "战斗", "name": "战斗"},
    {"id": "校园", "name": "校园"},
    {"id": "异世界", "name": "异世界"},
    {"id": "原创", "name": "原创"},
    {"id": "治愈", "name": "治愈"},
    {"id": "机战", "name": "机战"},
]

ANIME_KINDS = [
    {"id": "", "name": "全部类型"},
    {"id": "tv", "name": "TV 番剧"},
    {"id": "movie", "name": "剧场版"},
    {"id": "ova", "name": "OVA / 特别篇"},
]

ANIME_REGIONS = [
    {"id": "", "name": "全部地区"},
    {"id": "日本", "name": "日本"},
    {"id": "中国", "name": "中国"},
    {"id": "欧美", "name": "欧美"},
    {"id": "美国", "name": "美国"},
    {"id": "韩国", "name": "韩国"},
]

_BGM_REGION_MAP = {
    "日本": "日本",
    "日本动画": "日本",
    "中国": "中国大陆",
    "中国大陆": "中国大陆",
    "国产": "中国大陆",
    "国产动画": "中国大陆",
    "国漫": "中国大陆",
    "中国香港": "中国香港",
    "中国台湾": "中国台湾",
    "台湾": "中国台湾",
    "欧美": "欧美",
    "美国": "美国",
    "韩国": "韩国",
    "英国": "英国",
    "法国": "法国",
}

_BGM_NOISE_TAGS = frozenset({
    "TV", "OVA", "OAD", "WEB", "SP", "剧场版", "电影", "短片", "动态漫画",
    "漫画改", "漫改", "轻小说改", "轻改", "小说改", "游戏改", "GAL改", "网文改",
    "日本", "中国", "中国大陆", "中国香港", "中国台湾", "欧美", "美国", "韩国", "英国", "法国",
    "国产", "国漫", "日本动画", "国产动画", "动画", "番剧",
})

_BGM_KNOWN_GENRES = frozenset({
    "科幻", "奇幻", "喜剧", "恋爱", "日常", "悬疑", "战斗", "校园", "异世界",
    "原创", "治愈", "机战", "搞笑", "冒险", "动作", "剧情", "恐怖", "推理",
    "运动", "美食", "音乐", "历史", "催泪", "励志", "百合", "后宫", "职场",
    "亲子", "魔法", "热血", "致郁", "智斗", "穿越", "转生", "战争", "犯罪",
    "惊悚", "武侠", "仙侠", "玄幻", "青春", "偶像", "特摄", "泡面番",
})

_KIND_TO_TAG = {
    "tv": "TV",
    "movie": "剧场版",
    "ova": "OVA",
}


def map_bgm_platform_to_kind(platform: str, tags: list[str] | None = None) -> str:
    p = (platform or "").strip().lower()
    if "剧场" in p or "movie" in p or "电影" in p:
        return "movie"
    if "ova" in p or "oad" in p or "sp" in p:
        return "ova"
    tset = {str(t).upper() for t in (tags or [])}
    if "剧场版" in tset or "MOVIE" in tset:
        return "movie"
    if "OVA" in tset or "OAD" in tset:
        return "ova"
    return "tv"


def _extract_infobox_aliases(raw: dict[str, Any]) -> tuple[list[str], str]:
    """Extract deduplicated aliases and the best English title from a Bangumi infobox."""
    if not isinstance(raw, dict):
        return [], ""
    allowed_keys = {"别名", "英文名", "中文名", "日文名"}
    aliases: list[str] = []
    records: list[tuple[str, str]] = []
    seen: set[str] = set()

    def _is_url(text: str) -> bool:
        low = text.lower()
        return low.startswith(("http://", "https://", "www.")) or "://" in low

    def _add(text: Any, label: str) -> None:
        if len(aliases) >= 12:
            return
        cand = str(text or "").strip()
        if not cand or cand in seen or _is_url(cand):
            return
        seen.add(cand)
        aliases.append(cand)
        records.append((cand, label))

    infobox = raw.get("infobox") or []
    if not isinstance(infobox, list):
        return [], ""
    for entry in infobox:
        if not isinstance(entry, dict):
            continue
        outer_key = str(entry.get("key") or entry.get("k") or "").strip()
        if outer_key not in allowed_keys:
            continue
        value = entry.get("value")
        if value is None:
            value = entry.get("v")
        if isinstance(value, str):
            _add(value, outer_key)
        elif isinstance(value, list):
            for val in value:
                if isinstance(val, str):
                    _add(val, outer_key)
                elif isinstance(val, dict):
                    label = str(val.get("k") or val.get("key") or outer_key).strip()
                    text = val.get("v")
                    if text is None:
                        text = val.get("value")
                    if isinstance(text, str):
                        _add(text, label)
        elif isinstance(value, dict):
            label = str(value.get("k") or value.get("key") or outer_key).strip()
            text = value.get("v")
            if text is None:
                text = value.get("value")
            if isinstance(text, str):
                _add(text, label)

    def _is_clean_ascii(text: str) -> bool:
        return bool(
            re.search(r"[A-Za-z]", text)
            and text.isascii()
            and all(ch.isprintable() for ch in text)
        )

    english_title = ""
    for cand, label in records:
        label_low = label.lower()
        if ("英文" in label or "english" in label_low) and _is_clean_ascii(cand):
            english_title = cand
            break
    if not english_title:
        for cand, _ in records:
            if _is_clean_ascii(cand):
                english_title = cand
                break
    return aliases, english_title


class BangumiClient:
    def __init__(self, store: DataStore):
        self.store = store
        self._sf_guard = threading.Lock()
        self._sf_locks: dict[str, threading.Lock] = {}
        self._swr_guard = threading.Lock()
        self._swr_inflight: set[str] = set()
        # Allow 4 concurrent Bangumi search requests so 20-item page chunks load in ~1s without tripping rate limits
        self._search_sem = threading.BoundedSemaphore(4)

    def _get_sf_lock(self, key: str) -> threading.Lock:
        with self._sf_guard:
            lk = self._sf_locks.get(key)
            if lk is None:
                if len(self._sf_locks) > 256:
                    self._sf_locks.clear()
                lk = threading.Lock()
                self._sf_locks[key] = lk
            return lk

    def _ctx(self) -> tuple[dict[str, str], str]:
        st = self.store.get_settings()
        headers = {
            "User-Agent": BGM_UA,
            "Accept": "application/json",
        }
        tok = str(st.get("bgm_token") or "").strip()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        proxy_url = (
            str(st.get("proxy_url") or "").strip()
            if (st.get("proxy_enabled") and st.get("bgm_use_proxy", True))
            else ""
        )
        return headers, proxy_url

    def _fetch_upstream(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        ttl_sec: int = 3600,
        timeout: int = 18,
        ck: str,
    ) -> Any:
        headers, proxy_url = self._ctx()
        is_search = path.startswith("/v0/search/")
        if is_search:
            with self._search_sem:
                resp = http_request(
                    f"{BGM_API_BASE}{path}",
                    method=method,
                    params=params,
                    json_body=json_body,
                    headers=headers,
                    proxy_url=proxy_url,
                    timeout=timeout,
                )
        else:
            resp = http_request(
                f"{BGM_API_BASE}{path}",
                method=method,
                params=params,
                json_body=json_body,
                headers=headers,
                proxy_url=proxy_url,
                timeout=timeout,
            )
        data = resp.json()
        self.store.cache_set(ck, data, ttl_sec=ttl_sec)
        return data

    def _req(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        ttl_sec: int = 3600,
        timeout: int = 18,
        swr: bool = True,
    ) -> Any:
        ck_raw = f"bgm:{method}:{path}:{json.dumps(params or {}, sort_keys=True)}:{json.dumps(json_body or {}, sort_keys=True)}"
        ck = "bgm_" + hashlib.sha256(ck_raw.encode("utf-8")).hexdigest()[:32]
        cached = self.store.cache_get(ck)
        if cached is not None:
            return cached

        # Stale-While-Revalidate: return expired cached data in 0ms while refreshing once in background
        if swr:
            stale = self.store.cache_get(ck, allow_stale=True)
            if stale is not None:
                should_refresh = False
                with self._swr_guard:
                    if ck not in self._swr_inflight and len(self._swr_inflight) < 64:
                        self._swr_inflight.add(ck)
                        should_refresh = True
                if should_refresh:
                    def _bg_refresh() -> None:
                        try:
                            self._fetch_upstream(
                                method, path, params=params, json_body=json_body,
                                ttl_sec=ttl_sec, timeout=timeout, ck=ck,
                            )
                        except Exception:
                            pass
                        finally:
                            with self._swr_guard:
                                self._swr_inflight.discard(ck)
                    threading.Thread(target=_bg_refresh, name="bgm-swr", daemon=True).start()
                return stale

        with self._get_sf_lock(ck):
            cached2 = self.store.cache_get(ck)
            if cached2 is not None:
                return cached2
            try:
                return self._fetch_upstream(
                    method, path, params=params, json_body=json_body,
                    ttl_sec=ttl_sec, timeout=timeout, ck=ck,
                )
            except Exception:
                stale2 = self.store.cache_get(ck, allow_stale=True)
                if stale2 is not None:
                    return stale2
                raise

    def test_connection(self) -> dict[str, Any]:
        cal = self._req("GET", "/calendar", ttl_sec=300, timeout=15)
        ok = isinstance(cal, list) and len(cal) > 0
        return {"ok": ok, "message": f"BANGUMI 连通正常，当季放送组 {len(cal)} 组" if ok else "BANGUMI 返回异常"}

    @staticmethod
    def _normalize_subject(raw: dict[str, Any]) -> dict[str, Any]:
        name_jp = str(raw.get("name") or "")
        name_cn = str(raw.get("name_cn") or "") or name_jp
        date_str = str(raw.get("date") or raw.get("air_date") or "")
        year = date_str[:4] if len(date_str) >= 4 else ""
        imgs = raw.get("images") if isinstance(raw.get("images"), dict) else {}
        poster_url = str(imgs.get("large") or imgs.get("common") or imgs.get("medium") or "")
        if poster_url.startswith("http://lain.bgm.tv/"):
            poster_url = "https://" + poster_url[7:]
        rating_obj = raw.get("rating") if isinstance(raw.get("rating"), dict) else {}
        score = round(float(rating_obj.get("score") or raw.get("score") or 0.0), 1)
        platform = str(raw.get("platform") or "")
        meta_tags = [str(t).strip() for t in (raw.get("meta_tags") or []) if str(t).strip()] if isinstance(raw.get("meta_tags"), list) else []
        tag_names = [
            str(t.get("name") or "").strip() if isinstance(t, dict) else str(t).strip()
            for t in (raw.get("tags") or [])[:16]
        ]
        tag_names = [t for t in tag_names if t]
        kind = map_bgm_platform_to_kind(platform, meta_tags + tag_names)

        regions: list[str] = []
        for t in meta_tags + tag_names:
            mapped = _BGM_REGION_MAP.get(t)
            if mapped and mapped not in regions:
                regions.append(mapped)
            if len(regions) >= 2:
                break

        genres: list[str] = []
        for t in meta_tags:
            if t in _BGM_NOISE_TAGS or t in _BGM_REGION_MAP or t[:4].isdigit():
                continue
            if t not in genres:
                genres.append(t)
            if len(genres) >= 3:
                break
        if len(genres) < 3:
            for t in tag_names:
                if t in _BGM_KNOWN_GENRES and t not in genres:
                    genres.append(t)
                if len(genres) >= 3:
                    break

        return {
            "source": "bangumi",
            "media_type": "anime",
            "anime_kind": kind,
            "tmdb_id": "",
            "bgm_id": str(raw.get("id") or ""),
            "title": name_cn,
            "original_title": name_jp or name_cn,
            "year": year,
            "release_date": date_str,
            "rating": score,
            "rank": int(raw.get("rank") or rating_obj.get("rank") or 0),
            "overview": str(raw.get("summary") or ""),
            "poster_url": poster_url,
            "eps": int(raw.get("eps") or raw.get("total_episodes") or 0),
            "platform": platform,
            "tags": tag_names[:6],
            "genres": genres,
            "regions": regions,
        }

    @staticmethod
    def _extract_infobox_aliases(raw: dict[str, Any]) -> tuple[list[str], str]:
        return _extract_infobox_aliases(raw)

    def discover_or_chart(
        self,
        *,
        chart: str = "discover",
        period: str = "all",
        query: str = "",
        tag: str = "",
        region: str = "",
        anime_kind: str = "",
        year: str = "",
        min_rating: str = "",
        sort_by: str = "heat",
        page: int = 1,
        page_size: int = 30,
    ) -> dict[str, Any]:
        page = max(1, min(50, int(page or 1)))
        limit = max(10, min(100, int(page_size or 30)))
        offset = (page - 1) * limit
        today = datetime.date.today()
        today_str = today.isoformat()

        flt: dict[str, Any] = {"type": [2]}
        api_sort = str(sort_by or "").strip() or "heat"
        post_date_order = ""

        # Apply kind, tag, region, and rating filters in both discover and ranking modes
        tags: list[str] = []
        if tag.strip():
            tags.append(tag.strip())
        if anime_kind in _KIND_TO_TAG:
            tags.append(_KIND_TO_TAG[anime_kind])
        if tags:
            flt["tag"] = tags
        if region.strip():
            flt["meta_tags"] = [region.strip()]
        if min_rating.strip():
            flt["rating"] = [f">={min_rating.strip()}"]

        if query.strip():
            if api_sort in ("heat", "popularity.desc"):
                api_sort = "match"
            elif api_sort == "date_desc":
                api_sort = "heat"
                post_date_order = "desc"
            elif api_sort == "date_asc":
                api_sort = "rank"
                post_date_order = "asc"
            elif api_sort == "vote_average.desc":
                api_sort = "score"
        elif chart == "ranking":
            p = (period or "all").lower()
            if p == "week":
                since = (today - datetime.timedelta(days=35)).isoformat()
                flt["air_date"] = [f">={since}", f"<={today_str}"]
                api_sort = "heat"
            elif p == "month":
                since = (today - datetime.timedelta(days=95)).isoformat()
                flt["air_date"] = [f">={since}", f"<={today_str}"]
                flt["rank"] = [">0"]
                api_sort = "rank"
            elif p == "year":
                y_str = year.strip() if year.strip().isdigit() else str(today.year)
                if int(y_str) > today.year:
                    y_str = str(today.year)
                flt["air_date"] = [
                    f">={y_str}-01-01",
                    f"<={today_str}" if y_str == str(today.year) else f"<{int(y_str) + 1}-01-01",
                ]
                flt["rank"] = [">0"]
                api_sort = "rank"
            else:
                if year.strip().isdigit() and int(year.strip()) <= today.year:
                    y = int(year.strip())
                    flt["air_date"] = [f">={y}-01-01", f"<{y + 1}-01-01"]
                flt["rank"] = [">0"]
                api_sort = "rank"
        else:
            if year.strip().isdigit():
                y = int(year.strip())
                flt["air_date"] = [f">={y}-01-01", f"<{y + 1}-01-01"]

            if api_sort in ("popularity.desc",):
                api_sort = "heat"
            elif api_sort in ("vote_average.desc",):
                api_sort = "score"
            elif api_sort == "date_desc":
                api_sort = "heat"
                post_date_order = "desc"
                if "air_date" not in flt and "meta_tags" not in flt:
                    since = (today - datetime.timedelta(days=365)).isoformat()
                    flt["air_date"] = [f">={since}"]
            elif api_sort == "date_asc":
                api_sort = "rank"
                post_date_order = "asc"
                if "air_date" not in flt and "meta_tags" not in flt:
                    flt["air_date"] = [">=1960-01-01", "<=2005-12-31"]
                    flt["rank"] = [">0"]
            elif api_sort == "rank":
                flt["rank"] = [">0"]

        body: dict[str, Any] = {
            "keyword": query.strip(),
            "sort": api_sort,
            "filter": flt,
        }

        def _fetch_bgm_chunk(chunk_offset: int, chunk_limit: int, req_body: dict[str, Any], ttl: int = 6 * 3600) -> dict[str, Any]:
            res_obj = self._req(
                "POST",
                "/v0/search/subjects",
                params={"limit": chunk_limit, "offset": chunk_offset},
                json_body=req_body,
                ttl_sec=ttl,
                timeout=16,
            )
            return res_obj if isinstance(res_obj, dict) else {}

        def _fetch_bgm_paged(req_body: dict[str, Any], ttl: int = 6 * 3600) -> tuple[list[Any], int]:
            # Bangumi v0 search hard-caps each call at 20 items; fetch needed 20-item chunks concurrently!
            chunk_sz = 20
            chunks: list[tuple[int, int]] = []
            rem = limit
            cur_off = offset
            while rem > 0 and len(chunks) < 5:
                take = min(chunk_sz, rem)
                chunks.append((cur_off, take))
                cur_off += chunk_sz
                rem -= take

            if len(chunks) == 1:
                d = _fetch_bgm_chunk(chunks[0][0], chunks[0][1], req_body, ttl=ttl)
                r = d.get("data") or []
                return (r if isinstance(r, list) else []), int(d.get("total") or len(r))

            # For keyword queries, check first chunk first so short result sets don't waste parallel requests
            if query.strip():
                d0 = _fetch_bgm_chunk(chunks[0][0], chunks[0][1], req_body, ttl=ttl)
                rows0 = d0.get("data") if isinstance(d0.get("data"), list) else []
                tot0 = int(d0.get("total") or len(rows0))
                if len(rows0) < chunk_sz or offset + chunk_sz >= tot0:
                    return rows0[:limit], tot0
                chunk_results: dict[int, dict[str, Any]] = {0: d0}
                with ThreadPoolExecutor(max_workers=min(3, len(chunks) - 1)) as pool:
                    futs = {
                        pool.submit(_fetch_bgm_chunk, c_off, c_lim, req_body, ttl): idx
                        for idx, (c_off, c_lim) in enumerate(chunks[1:], start=1)
                    }
                    for fut in as_completed(futs):
                        idx = futs[fut]
                        try:
                            chunk_results[idx] = fut.result()
                        except Exception:
                            chunk_results[idx] = {}
            else:
                chunk_results = {}
                with ThreadPoolExecutor(max_workers=min(4, len(chunks))) as pool:
                    futs = {
                        pool.submit(_fetch_bgm_chunk, c_off, c_lim, req_body, ttl): idx
                        for idx, (c_off, c_lim) in enumerate(chunks)
                    }
                    for fut in as_completed(futs):
                        idx = futs[fut]
                        try:
                            chunk_results[idx] = fut.result()
                        except Exception:
                            if idx == 0:
                                raise
                            chunk_results[idx] = {}

            merged: list[Any] = []
            seen_ids: set[Any] = set()
            tot = 0
            for idx in range(len(chunks)):
                d = chunk_results.get(idx) or {}
                tot = max(tot, int(d.get("total") or 0))
                rows_i = d.get("data") if isinstance(d.get("data"), list) else []
                for row in rows_i:
                    if not isinstance(row, dict):
                        continue
                    rid = row.get("id")
                    if rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                    merged.append(row)
            return merged[:limit], max(tot, offset + len(merged))

        try:
            rows, total = _fetch_bgm_paged(body, ttl=6 * 3600)
        except Exception:
            if post_date_order and not year.strip() and "air_date" in flt:
                flt_simple = {k: v for k, v in flt.items() if k != "air_date"}
                rows, total = _fetch_bgm_paged(
                    {"keyword": query.strip(), "sort": "heat", "filter": flt_simple},
                    ttl=6 * 3600,
                )
            else:
                raise

        if not rows and "rank" in flt and page == 1:
            flt_relaxed = dict(flt)
            flt_relaxed.pop("rank", None)
            rows, total = _fetch_bgm_paged(
                {"keyword": query.strip(), "sort": "heat", "filter": flt_relaxed},
                ttl=1800,
            )

        items = [self._normalize_subject(r) for r in rows if isinstance(r, dict)]

        # Trim clearly unrelated tail noise while preserving the top Bangumi relevance hits
        # (including alias-matched results whose title/original_title differs from the query).
        q_clean = query.strip()
        if q_clean and len(items) > 10:
            q_compact = re.sub(r"[\s·‧・•:：!！?？\-_.,，。]+", "", q_clean.lower())
            q_tokens = re.findall(r"[\u4e00-\u9fff\u3040-\u30ff]{2,}|[a-z0-9]{2,}", q_clean.lower())
            # Also add sliding 2-char CJK bigrams for long titles so variants like '药屋少女' match cleanly
            cjk_bigrams: list[str] = []
            for tok in q_tokens:
                if len(tok) >= 4 and all("\u4e00" <= ch <= "\u9fff" for ch in tok):
                    cjk_bigrams.extend([tok[:2], tok[2:4]])
            if len(q_compact) >= 3:
                def _is_related(it: dict[str, Any]) -> bool:
                    aliases = it.get("aliases") or []
                    if isinstance(aliases, str):
                        aliases = [aliases]
                    alias_text = " ".join(str(a or "") for a in aliases) if isinstance(aliases, list) else ""
                    hay = re.sub(
                        r"[\s·‧・•:：!！?？\-_.,，。]+",
                        "",
                        f"{it.get('title', '')} {it.get('original_title', '')} {alias_text}".lower(),
                    )
                    return bool(
                        q_compact in hay
                        or any(t in hay for t in q_tokens)
                        or (cjk_bigrams and sum(1 for bg in cjk_bigrams if bg in hay) >= 2)
                    )

                trimmed = items[:8] + [it for it in items[8:] if _is_related(it)]
                if len(trimmed) < len(items):
                    items = trimmed
                    total = len(items) if page == 1 and len(rows) < limit else total

        if post_date_order == "desc":
            items.sort(key=lambda x: x.get("release_date") or "", reverse=True)
        elif post_date_order == "asc":
            items.sort(key=lambda x: x.get("release_date") or "9999-99-99")

        total_pages = max(1, min(50, (total + limit - 1) // limit))
        return {
            "items": items,
            "page": page,
            "total_pages": total_pages,
            "total_results": total,
        }

    def get_calendar(self) -> list[dict[str, Any]]:
        raw = self._req("GET", "/calendar", ttl_sec=3600)
        groups: list[dict[str, Any]] = []
        if not isinstance(raw, list):
            return groups
        for day in raw:
            if not isinstance(day, dict):
                continue
            wd = day.get("weekday") if isinstance(day.get("weekday"), dict) else {}
            items = [
                self._normalize_subject(it)
                for it in (day.get("items") or [])
                if isinstance(it, dict)
            ]
            groups.append({
                "weekday_id": int(wd.get("id") or 0),
                "weekday_cn": str(wd.get("cn") or ""),
                "weekday_en": str(wd.get("en") or ""),
                "items": items,
            })
        return groups

    def get_subject_episode_info(self, bgm_id: str) -> dict[str, Any]:
        """Return Bangumi single-season total_episodes, aired_episodes (<= today), poster_url, and air_date."""
        bid = str(bgm_id or "").strip()
        if not bid:
            return {"total": 0, "aired": 0, "air_date": "", "poster_url": ""}

        ck = f"bgm_ep_info_v2_{bid}"
        cached = self.store.cache_get(ck)
        if isinstance(cached, dict):
            return cached

        total = 0
        main_eps_field = 0
        aired = 0
        air_date = ""
        poster_url = ""
        today = datetime.date.today()
        today_str = today.isoformat()

        try:
            raw = self._req("GET", f"/v0/subjects/{bid}", ttl_sec=6 * 3600, timeout=10)
            if isinstance(raw, dict):
                norm = self._normalize_subject(raw)
                main_eps_field = int(raw.get("eps") or 0)
                total = int(norm.get("eps") or 0)
                air_date = str(norm.get("release_date") or "")
                poster_url = str(norm.get("poster_url") or "")
        except Exception:
            pass

        # Call /v0/episodes?type=0 when total is missing, came from total_episodes (which includes SP), or within airing window
        need_ep_list = total <= 0 or main_eps_field <= 0
        if not need_ep_list and len(air_date) >= 10:
            try:
                start_d = datetime.date.fromisoformat(air_date[:10])
                days = (today - start_d).days
                if 0 <= days < total * 7 + 21:
                    need_ep_list = True
            except Exception:
                pass

        if need_ep_list:
            try:
                ep_data = self._req(
                    "GET",
                    "/v0/episodes",
                    params={"subject_id": bid, "type": 0, "limit": 100, "offset": 0},
                    ttl_sec=6 * 3600,
                    timeout=5,
                )
                if isinstance(ep_data, dict):
                    ep_total = int(ep_data.get("total") or 0)
                    # type=0 strictly counts main episodes (excluding SP/OP/ED), so prefer it over total_episodes
                    if ep_total > 0 and (total <= 0 or main_eps_field <= 0 or ep_total != total):
                        total = ep_total
                    rows = ep_data.get("data") or []
                    aired_rows = [
                        r for r in rows
                        if isinstance(r, dict) and str(r.get("airdate") or "") and str(r.get("airdate")) <= today_str
                    ]
                    if aired_rows:
                        aired = len(aired_rows)
                    elif rows and all(not str(r.get("airdate") or "") for r in rows if isinstance(r, dict)):
                        aired = total
            except Exception:
                pass

        # Fast date-cadence calculation (instant fallback when /v0/episodes is slow or already finished)
        if aired <= 0 and total > 0 and len(air_date) >= 10:
            try:
                start_d = datetime.date.fromisoformat(air_date[:10])
                days = (today - start_d).days
                if days < 0:
                    aired = 0
                elif days >= total * 7 + 21:
                    aired = total
                else:
                    aired = min(total, max(1, days // 7 + 1))
            except Exception:
                aired = total
        elif aired <= 0 and total > 0:
            aired = total

        info = {"total": total, "aired": aired, "air_date": air_date, "poster_url": poster_url}
        if total > 0 or poster_url:
            self.store.cache_set(ck, info, ttl_sec=6 * 3600)
        return info

    def get_total_episodes(self, bgm_id: str) -> int:
        return int(self.get_subject_episode_info(bgm_id).get("total") or 0)

    def get_prequel_episode_offset(self, bgm_id: str, season_number: int) -> tuple[int, list[str]]:
        """Walk Bangumi's prequel chain to accumulate prior TV episodes and inherited aliases."""
        bid = str(bgm_id or "").strip()
        try:
            snum = int(season_number or 0)
        except (TypeError, ValueError):
            snum = 0
        if not bid or snum <= 1:
            return 0, []

        ck = f"bgm_prequel_off_v1_{bid}"
        try:
            cached = self.store.cache_get(ck)
        except Exception:
            cached = None
        if isinstance(cached, dict):
            cached_aliases = cached.get("aliases") or []
            alias_list = [
                str(a or "").strip()
                for a in cached_aliases
                if isinstance(cached_aliases, list) and str(a or "").strip()
            ] if isinstance(cached_aliases, list) else []
            return max(0, int(cached.get("offset") or 0)), alias_list[:16]

        offset = 0
        inherited_aliases: list[str] = []
        seen_aliases: set[str] = set()
        visited: set[str] = {bid}
        cur_id = bid
        failed = False

        def _add_alias(value: Any) -> None:
            text = str(value or "").strip()
            if not text or text in seen_aliases or len(inherited_aliases) >= 16:
                return
            low = text.lower()
            if low.startswith(("http://", "https://", "www.")) or "://" in low:
                return
            seen_aliases.add(text)
            inherited_aliases.append(text)

        def _subject_kind(*sources: dict[str, Any]) -> str:
            platform = ""
            tag_names: list[str] = []
            explicit_kind = ""
            for src in sources:
                if not isinstance(src, dict):
                    continue
                if not platform:
                    platform = str(src.get("platform") or "").strip()
                ak = str(src.get("anime_kind") or "").strip().lower()
                if not explicit_kind and ak in ("tv", "ova", "movie"):
                    explicit_kind = ak
                for field in ("meta_tags", "tags"):
                    raw_tags = src.get(field)
                    if isinstance(raw_tags, list):
                        for tag in raw_tags:
                            if isinstance(tag, dict):
                                name = str(tag.get("name") or "").strip()
                            else:
                                name = str(tag or "").strip()
                            if name:
                                tag_names.append(name)
            if explicit_kind:
                return explicit_kind
            return map_bgm_platform_to_kind(platform, tag_names)

        def _subject_eps(*sources: dict[str, Any]) -> int:
            for src in sources:
                if not isinstance(src, dict):
                    continue
                raw_eps = src.get("eps")
                if raw_eps in (None, ""):
                    raw_eps = src.get("total_episodes")
                try:
                    eps_val = int(raw_eps or 0)
                except (TypeError, ValueError):
                    eps_val = 0
                if eps_val > 0:
                    return eps_val
            return 0

        try:
            for _hop in range(5):
                try:
                    rel_data = self._req(
                        "GET",
                        f"/v0/subjects/{cur_id}/subjects",
                        ttl_sec=24 * 3600,
                        timeout=6,
                    )
                except Exception:
                    failed = True
                    break
                if isinstance(rel_data, dict):
                    rel_data = rel_data.get("data")
                if not isinstance(rel_data, list):
                    break

                candidates: list[tuple[dict[str, Any], dict[str, Any], str]] = []
                for rel in rel_data:
                    if not isinstance(rel, dict):
                        continue
                    rel_subject = rel.get("subject") if isinstance(rel.get("subject"), dict) else rel
                    relation = str(rel.get("relation") or rel_subject.get("relation") or "").strip()
                    raw_type = rel.get("type")
                    if raw_type is None:
                        raw_type = rel_subject.get("type")
                    try:
                        rel_type = int(raw_type or 0)
                    except (TypeError, ValueError):
                        rel_type = 0
                    prev_id = str(rel.get("id") or rel_subject.get("id") or "").strip()
                    if relation != "前传" or rel_type != 2 or not prev_id or prev_id in visited:
                        continue
                    candidates.append((rel, rel_subject, prev_id))
                if not candidates:
                    break

                loaded: list[dict[str, Any]] = []
                for rel, rel_subject, prev_id in candidates:
                    prev_raw: dict[str, Any] = {}
                    try:
                        fetched = self._req(
                            "GET",
                            f"/v0/subjects/{prev_id}",
                            ttl_sec=7 * 24 * 3600,
                            timeout=6,
                        )
                        if isinstance(fetched, dict):
                            prev_raw = fetched
                    except Exception:
                        failed = True
                    kind = _subject_kind(prev_raw, rel_subject, rel)
                    loaded.append({
                        "id": prev_id,
                        "rel": rel,
                        "rel_subject": rel_subject,
                        "raw": prev_raw,
                        "kind": kind,
                    })

                # Prefer a TV prequel over OVA/movie entries on the same relation list.
                tv_candidates = [c for c in loaded if c["kind"] == "tv"]
                chosen = tv_candidates[0] if tv_candidates else loaded[0]
                prev_id = chosen["id"]
                visited.add(prev_id)
                cur_id = prev_id

                if chosen["kind"] != "tv":
                    continue

                prev_raw = chosen["raw"]
                rel_subject = chosen["rel_subject"]
                rel = chosen["rel"]
                prev_eps = _subject_eps(prev_raw, rel_subject, rel)
                if prev_eps <= 0:
                    try:
                        prev_eps = max(0, int(self.get_total_episodes(prev_id) or 0))
                    except Exception:
                        failed = True
                        prev_eps = 0
                offset += prev_eps

                for src in (prev_raw, rel_subject, rel):
                    if not isinstance(src, dict):
                        continue
                    _add_alias(src.get("name_cn"))
                    _add_alias(src.get("name"))
                    info_aliases, _ = self._extract_infobox_aliases(src)
                    for alias in info_aliases:
                        _add_alias(alias)
        except Exception:
            failed = True

        result_aliases = inherited_aliases[:16]
        if not failed:
            try:
                self.store.cache_set(
                    ck,
                    {"offset": offset, "aliases": result_aliases},
                    ttl_sec=7 * 24 * 3600,
                )
            except Exception:
                pass
        return offset, result_aliases

    def get_detail(self, bgm_id: str) -> dict[str, Any]:
        raw = self._req("GET", f"/v0/subjects/{bgm_id}", ttl_sec=3600, timeout=15)
        raw_subject = raw if isinstance(raw, dict) else {}
        item = self._normalize_subject(raw_subject)
        aliases, english_title = self._extract_infobox_aliases(raw_subject)
        item["aliases"] = aliases
        item["english_title"] = english_title
        eps = int(item.get("eps") or 0)
        if eps <= 0 and item.get("anime_kind") != "movie":
            eps = self.get_total_episodes(bgm_id)
            item["eps"] = eps
        # Detect real season number from Bangumi subject title ('第二季'/'第3期'/'Season 2' -> season 2/3)
        detected_season = (
            extract_explicit_season(str(item.get("title") or ""))
            or extract_explicit_season(str(item.get("original_title") or ""))
            or 1
        )
        try:
            episode_offset, inherited_aliases = self.get_prequel_episode_offset(str(bgm_id), detected_season)
        except Exception:
            episode_offset, inherited_aliases = 0, []
        merged_aliases: list[str] = []
        seen_aliases: set[str] = set()
        for alias in [*aliases, *inherited_aliases]:
            text = str(alias or "").strip()
            if not text or text in seen_aliases:
                continue
            seen_aliases.add(text)
            merged_aliases.append(text)
            if len(merged_aliases) >= 16:
                break
        item["aliases"] = merged_aliases
        item["seasons"] = [
            {
                "season_number": detected_season,
                "name": f"第 {detected_season} 季",
                "episode_count": eps,
                "air_date": item.get("release_date") or "",
                "episode_offset": episode_offset,
            }
        ]
        item["season_episode_offset"] = episode_offset
        item["status"] = "已完结" if (eps > 0 and item.get("year") and int(item["year"]) < datetime.date.today().year) else "连载/待定"
        item["is_completed"] = bool(item["anime_kind"] in ("movie", "ova"))
        return item
