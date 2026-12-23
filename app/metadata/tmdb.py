# -*- coding: utf-8 -*-
"""TMDB v3 metadata, discovery, period rankings with filters, and official poster matching client."""
from __future__ import annotations

import datetime
import hashlib
import json
import re
from typing import Any

from app.core.http_client import http_request
from app.db import DataStore

TMDB_API_BASE = "https://api.themoviedb.org/3"
TMDB_IMG_BASE = "https://image.tmdb.org/t/p/w500"

# Exclude Animation (16), News (10763), Reality/Variety (10764), Talk (10767) from TV drama channel
TV_EXCLUDED_GENRE_IDS = frozenset({16, 10763, 10764, 10767})
TV_EXCLUDED_GENRES_PARAM = "16,10763,10764,10767"

MOVIE_GENRES = [
    {"id": "", "name": "全部类型"},
    {"id": "28", "name": "动作"},
    {"id": "12", "name": "冒险"},
    {"id": "35", "name": "喜剧"},
    {"id": "80", "name": "犯罪"},
    {"id": "18", "name": "剧情"},
    {"id": "14", "name": "奇幻"},
    {"id": "27", "name": "恐怖"},
    {"id": "9648", "name": "悬疑"},
    {"id": "10749", "name": "爱情"},
    {"id": "878", "name": "科幻"},
    {"id": "53", "name": "惊悚"},
    {"id": "10752", "name": "战争"},
    {"id": "36", "name": "历史"},
    {"id": "10751", "name": "家庭"},
    {"id": "99", "name": "纪录片"},
]

TV_GENRES = [
    {"id": "", "name": "全部类型"},
    {"id": "18", "name": "剧情"},
    {"id": "35", "name": "喜剧"},
    {"id": "10759", "name": "动作冒险"},
    {"id": "80", "name": "犯罪"},
    {"id": "9648", "name": "悬疑"},
    {"id": "10765", "name": "科幻奇幻"},
    {"id": "10751", "name": "家庭"},
    {"id": "10768", "name": "战争政治"},
    {"id": "37", "name": "西部"},
    {"id": "10766", "name": "都市情感"},
    {"id": "99", "name": "纪录片"},
]

REGIONS = [
    {"id": "", "name": "全部地区"},
    {"id": "CN", "name": "中国大陆"},
    {"id": "HK", "name": "中国香港"},
    {"id": "TW", "name": "中国台湾"},
    {"id": "US", "name": "美国"},
    {"id": "GB", "name": "英国"},
    {"id": "JP", "name": "日本"},
    {"id": "KR", "name": "韩国"},
    {"id": "FR", "name": "法国"},
    {"id": "DE", "name": "德国"},
]

_SEASON_SUFFIX_RE = re.compile(
    r"(?:\s*(?:第[一二三四五六七八九十0-9]+[季期部]|Season\s*\d+|S\d{1,2}|Part\s*\d+|"
    r"第\d+クール|第\d+部分|II|III|IV|特别篇|特別篇|OVA|OAD|剧场版|劇場版)\s*)+$",
    re.I,
)


class TmdbError(RuntimeError):
    pass


class TmdbClient:
    def __init__(self, store: DataStore):
        self.store = store

    def is_configured(self) -> bool:
        st = self.store.get_settings()
        return bool(str(st.get("tmdb_api_key") or "").strip())

    def _ctx(self) -> tuple[str, str, str]:
        st = self.store.get_settings()
        api_key = str(st.get("tmdb_api_key") or "").strip()
        if not api_key:
            raise TmdbError("未配置 TMDB API KEY，请前往系统设置填写")
        lang = str(st.get("tmdb_language") or "zh-CN")
        proxy_url = (
            str(st.get("proxy_url") or "").strip()
            if (st.get("proxy_enabled") and st.get("tmdb_use_proxy", True))
            else ""
        )
        return api_key, lang, proxy_url

    def _get(self, path: str, params: dict[str, Any] | None = None, ttl_sec: int = 1800) -> dict[str, Any]:
        api_key, lang, proxy_url = self._ctx()
        q = dict(params or {})
        q.setdefault("language", lang)
        ck_raw = f"tmdb:{path}:{json.dumps(q, sort_keys=True)}"
        ck = "tmdb_" + hashlib.sha256(ck_raw.encode("utf-8")).hexdigest()[:32]
        cached = self.store.cache_get(ck)
        if cached is not None:
            return cached

        headers: dict[str, str] = {"Accept": "application/json"}
        if len(api_key) > 64 and "." in api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        else:
            q["api_key"] = api_key

        resp = http_request(
            f"{TMDB_API_BASE}{path}",
            params=q,
            headers=headers,
            proxy_url=proxy_url,
            timeout=20,
        )
        data = resp.json()
        if isinstance(data, dict):
            self.store.cache_set(ck, data, ttl_sec=ttl_sec)
        return data

    def test_connection(self) -> dict[str, Any]:
        data = self._get("/configuration", ttl_sec=60)
        ok = bool(data.get("images"))
        return {"ok": ok, "message": "TMDB 接口连通正常" if ok else "TMDB 返回异常"}

    @staticmethod
    def _normalize_item(raw: dict[str, Any], media_type: str) -> dict[str, Any]:
        is_movie = media_type == "movie"
        title = str(raw.get("title" if is_movie else "name") or "")
        orig = str(raw.get("original_title" if is_movie else "original_name") or title)
        date_str = str(raw.get("release_date" if is_movie else "first_air_date") or "")
        year = date_str[:4] if len(date_str) >= 4 else ""
        poster = str(raw.get("poster_path") or "")
        poster_url = f"{TMDB_IMG_BASE}{poster}" if poster else ""
        return {
            "source": "tmdb",
            "media_type": media_type,
            "anime_kind": "",
            "tmdb_id": str(raw.get("id") or ""),
            "bgm_id": "",
            "title": title or orig,
            "original_title": orig or title,
            "year": year,
            "release_date": date_str,
            "rating": round(float(raw.get("vote_average") or 0.0), 1),
            "vote_count": int(raw.get("vote_count") or 0),
            "overview": str(raw.get("overview") or ""),
            "poster_url": poster_url,
            "genre_ids": raw.get("genre_ids") or [],
        }

    def discover_or_chart(
        self,
        media_type: str,
        *,
        chart: str = "discover",
        period: str = "week",
        query: str = "",
        genre: str = "",
        region: str = "",
        year: str = "",
        min_rating: str = "",
        sort_by: str = "popularity.desc",
        page: int = 1,
    ) -> dict[str, Any]:
        page = max(1, min(50, int(page or 1)))
        is_movie = media_type == "movie"
        today = datetime.date.today()
        today_str = today.isoformat()
        date_field = "primary_release_date" if is_movie else "first_air_date"

        def _apply_common_filters(p: dict[str, Any]) -> None:
            if not is_movie:
                p["without_genres"] = TV_EXCLUDED_GENRES_PARAM
            if genre:
                p["with_genres"] = genre
            if region:
                p["with_origin_country"] = region
            if min_rating:
                p["vote_average.gte"] = min_rating
                p.setdefault("vote_count.gte", 15)

        if query.strip():
            ep = "/search/movie" if is_movie else "/search/tv"
            params: dict[str, Any] = {"query": query.strip(), "page": page}
            if year.strip():
                params["year" if is_movie else "first_air_date_year"] = year.strip()
            data = self._get(ep, params, ttl_sec=600)
        elif chart == "ranking":
            p = (period or "week").lower()
            has_extra = bool(genre or region or min_rating or year)
            if p == "week" and not has_extra:
                data = self._get(f"/trending/{'movie' if is_movie else 'tv'}/week", {"page": page})
            elif p == "week":
                week_ago = (today - datetime.timedelta(days=14)).isoformat()
                params = {
                    "page": page,
                    "sort_by": "popularity.desc",
                    f"{date_field}.gte": week_ago,
                    f"{date_field}.lte": today_str,
                }
                _apply_common_filters(params)
                if year:
                    params["primary_release_year" if is_movie else "first_air_date_year"] = year
                data = self._get(f"/discover/{'movie' if is_movie else 'tv'}", params)
            elif p == "month":
                month_ago = (today - datetime.timedelta(days=30)).isoformat()
                params = {
                    "page": page,
                    "sort_by": "popularity.desc",
                    f"{date_field}.gte": month_ago,
                    f"{date_field}.lte": today_str,
                }
                _apply_common_filters(params)
                data = self._get(f"/discover/{'movie' if is_movie else 'tv'}", params)
            elif p == "year":
                target_year = year.strip() if year.strip().isdigit() else str(today.year)
                params = {
                    "page": page,
                    "sort_by": "vote_average.desc",
                    "vote_count.gte": 120 if is_movie else 40,
                    f"{date_field}.gte": f"{target_year}-01-01",
                    f"{date_field}.lte": f"{target_year}-12-31" if target_year != str(today.year) else today_str,
                }
                _apply_common_filters(params)
                data = self._get(f"/discover/{'movie' if is_movie else 'tv'}", params)
            else:
                params = {
                    "page": page,
                    "sort_by": "vote_average.desc",
                    "vote_count.gte": 1200 if is_movie else 300,
                }
                _apply_common_filters(params)
                if year:
                    params["primary_release_year" if is_movie else "first_air_date_year"] = year
                data = self._get(f"/discover/{'movie' if is_movie else 'tv'}", params)
        else:
            ep = "/discover/movie" if is_movie else "/discover/tv"
            if sort_by == "recent":
                # Recent releases / currently airing window with full filter support
                recent_start = (today - datetime.timedelta(days=45)).isoformat()
                recent_end = (today + datetime.timedelta(days=7)).isoformat()
                params = {
                    "page": page,
                    "sort_by": f"{date_field}.desc",
                    f"{date_field}.gte": recent_start,
                    f"{date_field}.lte": recent_end,
                    "vote_count.gte": 5 if is_movie else 3,
                }
            else:
                params = {
                    "page": page,
                    "sort_by": sort_by or "popularity.desc",
                    "vote_count.gte": 20 if sort_by == "vote_average.desc" else 0,
                }
            _apply_common_filters(params)
            if year and sort_by != "recent":
                params["primary_release_year" if is_movie else "first_air_date_year"] = year
            data = self._get(ep, params)

        raw_rows = [r for r in (data.get("results") or []) if isinstance(r, dict)]
        if not is_movie and not query.strip():
            # Strictly keep animation, variety, talk, and news shows out of TV drama channel
            raw_rows = [
                r for r in raw_rows
                if not (TV_EXCLUDED_GENRE_IDS & set(int(g) for g in (r.get("genre_ids") or []) if str(g).isdigit()))
            ]

        items = [self._normalize_item(r, media_type) for r in raw_rows]
        return {
            "items": items,
            "page": int(data.get("page") or page),
            "total_pages": min(50, int(data.get("total_pages") or 1)),
            "total_results": int(data.get("total_results") or len(items)),
        }

    def find_official_anime_poster(
        self,
        *,
        bgm_id: str,
        title: str,
        original_title: str,
        anime_kind: str = "tv",
    ) -> dict[str, str]:
        """Resolve an official vertical 2:3 TMDB poster for a Bangumi seasonal anime (cached 7 days)."""
        if not self.is_configured():
            return {}
        ck = f"tmdb_bgm_poster_v1_{bgm_id}"
        cached = self.store.cache_get(ck)
        if isinstance(cached, dict):
            return cached

        candidates_q: list[str] = []
        for raw_t in (original_title, title):
            t = (raw_t or "").strip()
            if not t:
                continue
            if t not in candidates_q:
                candidates_q.append(t)
            cleaned = _SEASON_SUFFIX_RE.sub("", t).strip(" -：:·")
            if cleaned and len(cleaned) >= 2 and cleaned not in candidates_q:
                candidates_q.append(cleaned)

        ep = "/search/movie" if anime_kind == "movie" else "/search/tv"
        result: dict[str, str] = {}
        for q in candidates_q[:3]:
            try:
                data = self._get(ep, {"query": q, "page": 1}, ttl_sec=86400)
            except Exception:
                continue
            rows = [r for r in (data.get("results") or []) if isinstance(r, dict) and r.get("poster_path")]
            if not rows:
                continue
            anim_rows = [r for r in rows if 16 in (r.get("genre_ids") or [])]
            pick = anim_rows[0] if anim_rows else rows[0]
            poster_path = str(pick.get("poster_path") or "")
            if poster_path:
                result = {
                    "poster_url": f"{TMDB_IMG_BASE}{poster_path}",
                    "tmdb_id": str(pick.get("id") or ""),
                }
                break

        self.store.cache_set(ck, result, ttl_sec=7 * 86400)
        return result

    def get_detail(self, media_type: str, tmdb_id: str) -> dict[str, Any]:
        is_movie = media_type == "movie"
        raw = self._get(f"/{'movie' if is_movie else 'tv'}/{tmdb_id}", ttl_sec=3600)
        item = self._normalize_item(raw, media_type)
        item["genres"] = [str(g.get("name") or "") for g in (raw.get("genres") or []) if isinstance(g, dict)]
        item["status"] = str(raw.get("status") or "")
        item["is_completed"] = item["status"].lower() in ("ended", "canceled", "released")
        item["runtime"] = int(raw.get("runtime") or 0)
        seasons = []
        if not is_movie:
            for s in raw.get("seasons") or []:
                if not isinstance(s, dict):
                    continue
                snum = int(s.get("season_number") or 0)
                if snum <= 0:
                    continue
                seasons.append({
                    "season_number": snum,
                    "name": str(s.get("name") or f"第 {snum} 季"),
                    "episode_count": int(s.get("episode_count") or 0),
                    "air_date": str(s.get("air_date") or ""),
                })
        item["seasons"] = seasons
        item["number_of_episodes"] = int(raw.get("number_of_episodes") or 0)
        return item
