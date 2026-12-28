# -*- coding: utf-8 -*-
"""TMDB v3 metadata, discovery, conflict-free period rankings, and detail client."""
from __future__ import annotations

import datetime
import hashlib
import json
import threading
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

ANIME_TMDB_GENRES = [
    {"id": "", "name": "全部标签"},
    {"id": "10759", "name": "动作冒险"},
    {"id": "10765", "name": "科幻奇幻"},
    {"id": "35", "name": "喜剧"},
    {"id": "18", "name": "剧情"},
    {"id": "9648", "name": "悬疑"},
    {"id": "80", "name": "犯罪"},
    {"id": "10751", "name": "家庭"},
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

TMDB_GENRE_NAME_MAP: dict[int, str] = {
    28: "动作",
    12: "冒险",
    16: "动画",
    35: "喜剧",
    80: "犯罪",
    99: "纪录片",
    18: "剧情",
    10751: "家庭",
    14: "奇幻",
    36: "历史",
    27: "恐怖",
    10402: "音乐",
    9648: "悬疑",
    10749: "爱情",
    878: "科幻",
    10770: "电视电影",
    53: "惊悚",
    10752: "战争",
    37: "西部",
    10759: "动作冒险",
    10762: "少儿",
    10763: "新闻",
    10764: "真人秀",
    10765: "科幻奇幻",
    10766: "都市情感",
    10767: "脱口秀",
    10768: "战争政治",
}

COUNTRY_NAME_MAP: dict[str, str] = {
    "CN": "中国大陆",
    "HK": "中国香港",
    "TW": "中国台湾",
    "US": "美国",
    "GB": "英国",
    "JP": "日本",
    "KR": "韩国",
    "FR": "法国",
    "DE": "德国",
    "IT": "意大利",
    "ES": "西班牙",
    "RU": "俄罗斯",
    "TH": "泰国",
    "IN": "印度",
    "CA": "加拿大",
    "AU": "澳大利亚",
    "TR": "土耳其",
    "SE": "瑞典",
    "DK": "丹麦",
    "NO": "挪威",
    "MX": "墨西哥",
    "BR": "巴西",
    "NL": "荷兰",
    "BE": "比利时",
    "PL": "波兰",
    "IE": "爱尔兰",
    "NZ": "新西兰",
    "SG": "新加坡",
    "MY": "马来西亚",
    "PH": "菲律宾",
    "ID": "印尼",
    "VN": "越南",
    "AR": "阿根廷",
    "CO": "哥伦比亚",
    "IL": "以色列",
    "ZA": "南非",
    "FI": "芬兰",
    "AT": "奥地利",
    "CH": "瑞士",
    "CZ": "捷克",
    "UA": "乌克兰",
    "GR": "希腊",
    "PT": "葡萄牙",
    "EG": "埃及",
    "SA": "沙特",
}

LANG_REGION_MAP: dict[str, str] = {
    "ja": "日本",
    "ko": "韩国",
    "zh": "华语",
    "cn": "中国香港",
    "en": "欧美",
    "fr": "法国",
    "de": "德国",
    "es": "西语",
    "it": "意大利",
    "ru": "俄罗斯",
    "th": "泰国",
    "hi": "印度",
    "ta": "印度",
    "te": "印度",
    "ml": "印度",
    "tr": "土耳其",
    "sv": "瑞典",
    "da": "丹麦",
    "no": "挪威",
    "nb": "挪威",
    "pt": "葡语",
    "nl": "荷兰",
    "pl": "波兰",
    "id": "印尼",
    "vi": "越南",
    "ar": "阿拉伯",
    "fa": "伊朗",
    "uk": "乌克兰",
    "fi": "芬兰",
    "cs": "捷克",
    "el": "希腊",
    "he": "以色列",
    "tl": "菲律宾",
    "ms": "马来西亚",
}


class TmdbError(RuntimeError):
    pass


class TmdbClient:
    def __init__(self, store: DataStore):
        self.store = store
        self._sf_guard = threading.Lock()
        self._sf_locks: dict[str, threading.Lock] = {}

    def _get_sf_lock(self, key: str) -> threading.Lock:
        with self._sf_guard:
            lk = self._sf_locks.get(key)
            if lk is None:
                if len(self._sf_locks) > 256:
                    self._sf_locks.clear()
                lk = threading.Lock()
                self._sf_locks[key] = lk
            return lk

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

    def _get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        ttl_sec: int = 3600,
        timeout: int = 18,
    ) -> dict[str, Any]:
        api_key, lang, proxy_url = self._ctx()
        q = dict(params or {})
        q.setdefault("language", lang)
        ck_raw = f"tmdb:{path}:{json.dumps(q, sort_keys=True)}"
        ck = "tmdb_" + hashlib.sha256(ck_raw.encode("utf-8")).hexdigest()[:32]
        cached = self.store.cache_get(ck)
        if cached is not None:
            return cached

        with self._get_sf_lock(ck):
            cached2 = self.store.cache_get(ck)
            if cached2 is not None:
                return cached2

            headers: dict[str, str] = {"Accept": "application/json"}
            if len(api_key) > 64 and "." in api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            else:
                q["api_key"] = api_key

            try:
                resp = http_request(
                    f"{TMDB_API_BASE}{path}",
                    params=q,
                    headers=headers,
                    proxy_url=proxy_url,
                    timeout=timeout,
                )
                data = resp.json()
                if isinstance(data, dict):
                    self.store.cache_set(ck, data, ttl_sec=ttl_sec)
                return data
            except Exception:
                stale = self.store.cache_get(ck, allow_stale=True)
                if isinstance(stale, dict):
                    return stale
                raise

    def test_connection(self) -> dict[str, Any]:
        data = self._get("/configuration", ttl_sec=60)
        ok = bool(data.get("images"))
        return {"ok": ok, "message": "TMDB 接口连通正常" if ok else "TMDB 返回异常"}

    @staticmethod
    def _normalize_item(
        raw: dict[str, Any],
        media_type: str,
        *,
        exclude_animation_genre: bool = False,
        region_hint: str = "",
    ) -> dict[str, Any]:
        is_movie = media_type == "movie"
        title = str(raw.get("title" if is_movie else "name") or "")
        orig = str(raw.get("original_title" if is_movie else "original_name") or title)
        date_str = str(raw.get("release_date" if is_movie else "first_air_date") or "")
        year = date_str[:4] if len(date_str) >= 4 else ""
        poster = str(raw.get("poster_path") or "")
        poster_url = f"{TMDB_IMG_BASE}{poster}" if poster else ""

        genre_ids = [int(g) for g in (raw.get("genre_ids") or []) if str(g).isdigit()]
        genres: list[str] = []
        for gid in genre_ids:
            if exclude_animation_genre and gid == 16:
                continue
            label = TMDB_GENRE_NAME_MAP.get(gid)
            if label and label not in genres:
                genres.append(label)
            if len(genres) >= 3:
                break
        if not genres and isinstance(raw.get("genres"), list):
            for g in raw.get("genres") or []:
                if isinstance(g, dict):
                    gid = int(g.get("id") or 0)
                    if exclude_animation_genre and gid == 16:
                        continue
                    label = TMDB_GENRE_NAME_MAP.get(gid) or str(g.get("name") or "").strip()
                    if label and label not in genres:
                        genres.append(label)
                    if len(genres) >= 3:
                        break
        if not genres and 16 in genre_ids:
            genres.append("动画")

        regions: list[str] = []
        raw_countries: list[str] = []
        for c in (raw.get("origin_country") or []):
            cs = str(c or "").strip().upper()
            if cs:
                raw_countries.append(cs)
        if not raw_countries and isinstance(raw.get("production_countries"), list):
            for pc in (raw.get("production_countries") or []):
                if isinstance(pc, dict):
                    cs = str(pc.get("iso_3166_1") or "").strip().upper()
                    if cs:
                        raw_countries.append(cs)
        if not raw_countries and region_hint:
            raw_countries.append(region_hint.strip().upper())

        for code in raw_countries:
            rlabel = COUNTRY_NAME_MAP.get(code)
            if rlabel and rlabel not in regions:
                regions.append(rlabel)
            if len(regions) >= 2:
                break
        if not regions:
            ol = str(raw.get("original_language") or "").strip().lower()
            if ol and ol in LANG_REGION_MAP:
                regions.append(LANG_REGION_MAP[ol])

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
            "genre_ids": genre_ids,
            "genres": genres,
            "regions": regions,
        }

    def discover_or_chart(
        self,
        media_type: str,
        *,
        chart: str = "discover",
        period: str = "all",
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
        ep_discover = "/discover/movie" if is_movie else "/discover/tv"

        def _apply_common_filters(p: dict[str, Any]) -> None:
            if not is_movie:
                p["without_genres"] = TV_EXCLUDED_GENRES_PARAM
            if genre:
                p["with_genres"] = genre
            if region:
                p["with_origin_country"] = region
            if min_rating:
                p["vote_average.gte"] = min_rating
                p.setdefault("vote_count.gte", 10)

        def _fetch_with_vote_fallback(params: dict[str, Any]) -> dict[str, Any]:
            data = self._get(ep_discover, params)
            rows = data.get("results") or []
            if not rows and int(params.get("vote_count.gte") or 0) > 5 and page == 1:
                relaxed = dict(params)
                relaxed["vote_count.gte"] = 3
                data = self._get(ep_discover, relaxed)
            return data

        if query.strip():
            ep = "/search/movie" if is_movie else "/search/tv"
            params: dict[str, Any] = {"query": query.strip(), "page": page}
            if year.strip():
                params["year" if is_movie else "first_air_date_year"] = year.strip()
            data = self._get(ep, params, ttl_sec=600)
        elif chart == "ranking":
            p = (period or "all").lower()
            narrow_filter = bool(genre or region or min_rating or year)
            # Rolling windows (week/month) are mutually exclusive with past years
            if p == "week" and not (genre or region or min_rating):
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
                data = _fetch_with_vote_fallback(params)
            elif p == "month":
                month_ago = (today - datetime.timedelta(days=30)).isoformat()
                params = {
                    "page": page,
                    "sort_by": "popularity.desc",
                    f"{date_field}.gte": month_ago,
                    f"{date_field}.lte": today_str,
                }
                _apply_common_filters(params)
                data = _fetch_with_vote_fallback(params)
            elif p == "year":
                target_year = year.strip() if year.strip().isdigit() else str(today.year)
                if int(target_year) > today.year:
                    target_year = str(today.year)
                min_votes = 20 if (genre or region or min_rating) else (80 if is_movie else 30)
                params = {
                    "page": page,
                    "sort_by": "vote_average.desc",
                    "vote_count.gte": min_votes,
                    f"{date_field}.gte": f"{target_year}-01-01",
                    f"{date_field}.lte": f"{target_year}-12-31" if target_year != str(today.year) else today_str,
                }
                _apply_common_filters(params)
                data = _fetch_with_vote_fallback(params)
            else:
                # 历史榜: dynamically relax vote_count threshold when region/genre/year/rating filters narrow the pool
                min_votes = 40 if narrow_filter else (1000 if is_movie else 250)
                params = {
                    "page": page,
                    "sort_by": "vote_average.desc",
                    "vote_count.gte": min_votes,
                }
                _apply_common_filters(params)
                if year.strip().isdigit() and int(year.strip()) <= today.year:
                    params["primary_release_year" if is_movie else "first_air_date_year"] = year.strip()
                data = _fetch_with_vote_fallback(params)
        else:
            if sort_by == "recent":
                recent_start = (today - datetime.timedelta(days=45)).isoformat()
                recent_end = (today + datetime.timedelta(days=7)).isoformat()
                params = {
                    "page": page,
                    "sort_by": f"{date_field}.desc",
                    f"{date_field}.gte": recent_start,
                    f"{date_field}.lte": recent_end,
                    "vote_count.gte": 3 if is_movie else 2,
                }
            else:
                params = {
                    "page": page,
                    "sort_by": sort_by or "popularity.desc",
                    "vote_count.gte": 15 if sort_by == "vote_average.desc" else 0,
                }
            _apply_common_filters(params)
            if year and sort_by != "recent":
                params["primary_release_year" if is_movie else "first_air_date_year"] = year
            data = _fetch_with_vote_fallback(params)

        raw_rows = [r for r in (data.get("results") or []) if isinstance(r, dict)]
        if not is_movie and not query.strip():
            raw_rows = [
                r for r in raw_rows
                if not (TV_EXCLUDED_GENRE_IDS & set(int(g) for g in (r.get("genre_ids") or []) if str(g).isdigit()))
            ]

        items = [self._normalize_item(r, media_type, region_hint=region) for r in raw_rows]
        return {
            "items": items,
            "page": int(data.get("page") or page),
            "total_pages": min(50, int(data.get("total_pages") or 1)),
            "total_results": int(data.get("total_results") or len(items)),
        }

    def _resolve_episode_group_seasons(self, tmdb_id: str) -> list[dict[str, Any]]:
        """For TMDB TV/Anime where all seasons are merged into Season 1 (e.g. Apothecary Diaries 72 eps,
        Frieren 38 eps, Jujutsu Kaisen 59 eps), resolve the official TV 'Seasons' episode_group."""
        try:
            eg_data = self._get(f"/tv/{tmdb_id}/episode_groups", ttl_sec=24 * 3600, timeout=10)
        except Exception:
            return []
        candidates = [g for g in (eg_data.get("results") or []) if isinstance(g, dict)]
        if not candidates:
            return []

        # Prefer Type 6 (TV / Seasons) groups named 'Seasons' or containing '季'
        def _rank_group(g: dict[str, Any]) -> tuple[int, int, int]:
            gtype = int(g.get("type") or 0)
            gname = str(g.get("name") or "").strip().lower()
            gcnt = int(g.get("group_count") or 0)
            ecnt = int(g.get("episode_count") or 0)
            if gtype == 6 and gname in ("seasons", "season", "季", "分季"):
                prio = 4
            elif gtype == 6 and ("season" in gname or "季" in gname):
                prio = 3
            elif gtype == 6 and gcnt >= 2:
                prio = 2
            else:
                prio = 0
            return (prio, ecnt, -gcnt)

        candidates.sort(key=_rank_group, reverse=True)
        best = candidates[0]
        if _rank_group(best)[0] <= 0:
            return []

        try:
            detail = self._get(f"/tv/episode_group/{best['id']}", ttl_sec=24 * 3600, timeout=10)
        except Exception:
            return []

        raw_groups = [gr for gr in (detail.get("groups") or []) if isinstance(gr, dict)]
        season_groups: list[dict[str, Any]] = []
        for gr in sorted(raw_groups, key=lambda x: int(x.get("order") or 0)):
            order = int(gr.get("order") or 0)
            gname = str(gr.get("name") or "").strip()
            gname_l = gname.lower()
            if order <= 0 or any(k in gname_l for k in ("special", "ova", "oad", "extra", "特典", "特别篇", "番外")):
                continue
            eps = [e for e in (gr.get("episodes") or []) if isinstance(e, dict)]
            if not eps:
                continue
            first_air = str(eps[0].get("air_date") or "")
            season_groups.append({
                "raw_name": gname,
                "episode_count": len(eps),
                "air_date": first_air,
            })

        if len(season_groups) < 2:
            return []

        out: list[dict[str, Any]] = []
        cum_offset = 0
        for idx, sg in enumerate(season_groups, start=1):
            # Clean English 'Season 1' into Chinese '第 1 季' while keeping descriptive Chinese names
            rname = sg["raw_name"]
            if not rname or rname.lower().startswith("season "):
                display_name = f"第 {idx} 季"
            else:
                display_name = rname
            out.append({
                "season_number": idx,
                "name": display_name,
                "episode_count": sg["episode_count"],
                "air_date": sg["air_date"],
                "episode_offset": cum_offset,
            })
            cum_offset += sg["episode_count"]
        return out

    def get_detail(self, media_type: str, tmdb_id: str) -> dict[str, Any]:
        is_movie = media_type == "movie"
        raw = self._get(
            f"/{'movie' if is_movie else 'tv'}/{tmdb_id}",
            params={"append_to_response": "translations,alternative_titles"},
            ttl_sec=3600,
        )
        item = self._normalize_item(raw, media_type)

        # Resolve an English release title for international indexers (e.g. 独行月球 -> Moon Man).
        english_title = ""
        translations = (raw.get("translations") or {}).get("translations") or []
        if isinstance(translations, list):
            us_title = ""
            gb_title = ""
            any_title = ""
            for tr in translations:
                if not isinstance(tr, dict):
                    continue
                if str(tr.get("iso_639_1") or "").strip().lower() != "en":
                    continue
                data = tr.get("data") if isinstance(tr.get("data"), dict) else {}
                cand = str((data.get("title") if is_movie else data.get("name")) or "").strip()
                if not cand:
                    continue
                region = str(tr.get("iso_3166_1") or "").strip().upper()
                if region == "US" and not us_title:
                    us_title = cand
                elif region == "GB" and not gb_title:
                    gb_title = cand
                if not any_title:
                    any_title = cand
            english_title = us_title or gb_title or any_title
        if not english_title:
            alt_block = raw.get("alternative_titles") or {}
            alt_list = (
                alt_block.get("titles" if is_movie else "results")
                if isinstance(alt_block, dict)
                else []
            ) or []
            if isinstance(alt_list, list):
                alt_us = ""
                alt_gb = ""
                for alt in alt_list:
                    if not isinstance(alt, dict):
                        continue
                    region = str(alt.get("iso_3166_1") or "").strip().upper()
                    if region not in ("US", "GB"):
                        continue
                    cand = str(alt.get("title") or "").strip()
                    if not cand:
                        continue
                    if region == "US" and not alt_us:
                        alt_us = cand
                    elif region == "GB" and not alt_gb:
                        alt_gb = cand
                english_title = alt_us or alt_gb
        if not english_title:
            orig = str(item.get("original_title") or "").strip()
            if orig and all(ord(c) < 128 for c in orig):
                english_title = orig
        item["english_title"] = english_title

        item["genres"] = [str(g.get("name") or "") for g in (raw.get("genres") or []) if isinstance(g, dict)]
        item["status"] = str(raw.get("status") or "")
        item["is_completed"] = item["status"].lower() in ("ended", "canceled", "released")
        item["runtime"] = int(raw.get("runtime") or 0)
        seasons: list[dict[str, Any]] = []
        if not is_movie:
            cum_offset = 0
            for s in raw.get("seasons") or []:
                if not isinstance(s, dict):
                    continue
                snum = int(s.get("season_number") or 0)
                if snum <= 0:
                    continue
                ecnt = int(s.get("episode_count") or 0)
                seasons.append({
                    "season_number": snum,
                    "name": str(s.get("name") or f"第 {snum} 季"),
                    "episode_count": ecnt,
                    "air_date": str(s.get("air_date") or ""),
                    "episode_offset": cum_offset,
                })
                cum_offset += ecnt

            # Auto-split TMDB single-merged seasons (common for multi-season anime like Apothecary Diaries / Frieren / JJK)
            if len(seasons) == 1 and int(seasons[0].get("episode_count") or 0) >= 26:
                eg_seasons = self._resolve_episode_group_seasons(tmdb_id)
                if len(eg_seasons) >= 2:
                    seasons = eg_seasons

        item["seasons"] = seasons
        item["number_of_episodes"] = int(raw.get("number_of_episodes") or 0)
        return item

    def resolve_english_title(self, media_type: str, tmdb_id: str) -> str:
        """Best-effort English release title lookup via cached TMDB detail (never raises)."""
        tid = str(tmdb_id or "").strip()
        mt = str(media_type or "").strip().lower()
        if not tid or mt not in ("movie", "tv"):
            return ""
        try:
            detail = self.get_detail(mt, tid)
        except Exception:
            return ""
        return str(detail.get("english_title") or "").strip()
