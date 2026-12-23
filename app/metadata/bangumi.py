# -*- coding: utf-8 -*-
"""Bangumi API v0 client for Anime discovery, period rankings, seasonal calendar, and TV/Movie/OVA typing."""
from __future__ import annotations

import datetime
import hashlib
import json
from typing import Any

from app.core.http_client import http_request
from app.db import DataStore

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


class BangumiClient:
    def __init__(self, store: DataStore):
        self.store = store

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

    def _req(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        ttl_sec: int = 1800,
    ) -> Any:
        headers, proxy_url = self._ctx()
        ck_raw = f"bgm:{method}:{path}:{json.dumps(params or {}, sort_keys=True)}:{json.dumps(json_body or {}, sort_keys=True)}"
        ck = "bgm_" + hashlib.sha256(ck_raw.encode("utf-8")).hexdigest()[:32]
        cached = self.store.cache_get(ck)
        if cached is not None:
            return cached

        resp = http_request(
            f"{BGM_API_BASE}{path}",
            method=method,
            params=params,
            json_body=json_body,
            headers=headers,
            proxy_url=proxy_url,
            timeout=20,
        )
        data = resp.json()
        self.store.cache_set(ck, data, ttl_sec=ttl_sec)
        return data

    def test_connection(self) -> dict[str, Any]:
        cal = self._req("GET", "/calendar", ttl_sec=300)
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
        meta_tags = raw.get("meta_tags") if isinstance(raw.get("meta_tags"), list) else []
        tag_names = [
            str(t.get("name") or "") if isinstance(t, dict) else str(t)
            for t in (raw.get("tags") or [])[:10]
        ]
        kind = map_bgm_platform_to_kind(platform, meta_tags + tag_names)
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
            "tags": [t for t in tag_names if t][:6],
        }

    def discover_or_chart(
        self,
        *,
        chart: str = "discover",
        period: str = "week",
        query: str = "",
        tag: str = "",
        anime_kind: str = "",
        year: str = "",
        sort_by: str = "heat",
        page: int = 1,
    ) -> dict[str, Any]:
        page = max(1, min(50, int(page or 1)))
        limit = 20
        offset = (page - 1) * limit
        today = datetime.date.today()
        today_str = today.isoformat()

        flt: dict[str, Any] = {"type": [2]}
        sort = sort_by or "heat"

        # Apply kind and tag filters in both discover and ranking modes
        tags: list[str] = []
        if tag.strip():
            tags.append(tag.strip())
        if anime_kind in _KIND_TO_TAG:
            tags.append(_KIND_TO_TAG[anime_kind])
        if tags:
            flt["tag"] = tags

        if query.strip():
            if sort_by == "heat":
                sort = "match"
        elif chart == "ranking":
            p = (period or "week").lower()
            if p == "week":
                since = (today - datetime.timedelta(days=100)).isoformat()
                flt["air_date"] = [f">={since}", f"<={today_str}"]
                sort = "heat"
            elif p == "month":
                since = (today - datetime.timedelta(days=100)).isoformat()
                flt["air_date"] = [f">={since}", f"<={today_str}"]
                flt["rank"] = [">0"]
                sort = "rank"
            elif p == "year":
                y_str = year.strip() if year.strip().isdigit() else str(today.year)
                flt["air_date"] = [
                    f">={y_str}-01-01",
                    f"<={today_str}" if y_str == str(today.year) else f"<{int(y_str) + 1}-01-01",
                ]
                flt["rank"] = [">0"]
                sort = "rank"
            else:
                if year.strip() and year.strip().isdigit():
                    y = int(year.strip())
                    flt["air_date"] = [f">={y}-01-01", f"<{y + 1}-01-01"]
                flt["rank"] = [">0"]
                sort = "rank"
        else:
            if year.strip() and year.strip().isdigit():
                y = int(year.strip())
                flt["air_date"] = [f">={y}-01-01", f"<{y + 1}-01-01"]
            if sort == "rank":
                flt["rank"] = [">0"]

        body: dict[str, Any] = {
            "keyword": query.strip(),
            "sort": sort,
            "filter": flt,
        }
        data = self._req(
            "POST",
            "/v0/search/subjects",
            params={"limit": limit, "offset": offset},
            json_body=body,
            ttl_sec=900,
        )
        rows = data.get("data") if isinstance(data, dict) else []
        total = int(data.get("total") or len(rows)) if isinstance(data, dict) else len(rows)
        items = [self._normalize_subject(r) for r in rows if isinstance(r, dict)]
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

    def get_total_episodes(self, bgm_id: str) -> int:
        """Fetch accurate main episode count from Bangumi subject + episodes endpoint."""
        bid = str(bgm_id or "").strip()
        if not bid:
            return 0
        try:
            raw = self._req("GET", f"/v0/subjects/{bid}", ttl_sec=3600)
            if isinstance(raw, dict):
                eps = int(raw.get("eps") or raw.get("total_episodes") or 0)
                if eps > 0:
                    return eps
        except Exception:
            pass
        try:
            ep_data = self._req(
                "GET",
                "/v0/episodes",
                params={"subject_id": bid, "type": 0, "limit": 1, "offset": 0},
                ttl_sec=3600,
            )
            if isinstance(ep_data, dict):
                return int(ep_data.get("total") or 0)
        except Exception:
            pass
        return 0

    def get_detail(self, bgm_id: str) -> dict[str, Any]:
        raw = self._req("GET", f"/v0/subjects/{bgm_id}", ttl_sec=3600)
        item = self._normalize_subject(raw if isinstance(raw, dict) else {})
        eps = int(item.get("eps") or 0)
        if eps <= 0 and item.get("anime_kind") != "movie":
            eps = self.get_total_episodes(bgm_id)
            item["eps"] = eps
        item["seasons"] = [
            {
                "season_number": 1,
                "name": "第 1 季",
                "episode_count": eps,
                "air_date": item.get("release_date") or "",
            }
        ]
        item["status"] = "已完结" if (eps > 0 and item.get("year") and int(item["year"]) < datetime.date.today().year) else "连载/待定"
        item["is_completed"] = bool(item["anime_kind"] in ("movie", "ova"))
        return item
