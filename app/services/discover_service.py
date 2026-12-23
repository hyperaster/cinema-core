# -*- coding: utf-8 -*-
"""Unified discovery, conflict-free rankings, seasonal calendar (100% Bangumi posters), and release status enrichment."""
from __future__ import annotations

import datetime
import re
from typing import Any

from app.db import DataStore
from app.mediaserver.emby import MediaServerClient
from app.metadata.bangumi import ANIME_KINDS, ANIME_REGIONS, ANIME_TAGS, BangumiClient
from app.metadata.tmdb import ANIME_TMDB_GENRES, MOVIE_GENRES, REGIONS, TV_GENRES, TmdbClient

RANKING_PERIODS = [
    {"id": "all", "name": "历史"},
    {"id": "week", "name": "本周"},
    {"id": "month", "name": "本月"},
    {"id": "year", "name": "本年"},
]


def _norm_title(s: str) -> str:
    return re.sub(r"[\s\-_·:：!！?？.,，。'\"「」『』【】\[\]()（）]+", "", (s or "").lower())


def compute_release_status(item: dict[str, Any], media_type: str) -> str:
    """Classify item release availability from release_date: unreleased | theatrical | available."""
    date_str = str(item.get("release_date") or "").strip()
    if len(date_str) < 4:
        return "unreleased"
    today = datetime.date.today()
    try:
        if len(date_str) >= 10:
            rel_d = datetime.date.fromisoformat(date_str[:10])
        elif len(date_str) >= 7:
            rel_d = datetime.date(int(date_str[:4]), int(date_str[5:7]), 1)
        else:
            rel_d = datetime.date(int(date_str[:4]), 1, 1)
    except Exception:
        return "available"

    if rel_d > today:
        return "unreleased"
    if media_type == "movie" or item.get("anime_kind") == "movie":
        # Movies released within the last 45 days are typically still in theatrical window (no HD web/BD rip yet)
        if (today - rel_d).days <= 45:
            return "theatrical"
    return "available"


class DiscoverService:
    def __init__(self, store: DataStore, media_server: MediaServerClient | None = None):
        self.store = store
        self.tmdb = TmdbClient(store)
        self.bgm = BangumiClient(store)
        self.media_server = media_server or MediaServerClient(store)

    def get_filter_options(self, media_type: str) -> dict[str, Any]:
        if media_type == "movie":
            return {
                "genres": MOVIE_GENRES,
                "regions": REGIONS,
                "charts": [
                    {"id": "discover", "name": "分类筛选"},
                    {"id": "ranking", "name": "排行榜"},
                ],
                "periods": RANKING_PERIODS,
                "sorts": [
                    {"id": "popularity.desc", "name": "热度优先"},
                    {"id": "vote_average.desc", "name": "评分优先"},
                    {"id": "recent", "name": "近期上映"},
                ],
            }
        if media_type == "tv":
            return {
                "genres": TV_GENRES,
                "regions": REGIONS,
                "charts": [
                    {"id": "discover", "name": "分类筛选"},
                    {"id": "ranking", "name": "排行榜"},
                ],
                "periods": RANKING_PERIODS,
                "sorts": [
                    {"id": "popularity.desc", "name": "热度优先"},
                    {"id": "vote_average.desc", "name": "评分优先"},
                    {"id": "recent", "name": "近期上映"},
                ],
            }
        if self.tmdb.is_configured():
            return {
                "genres": ANIME_TMDB_GENRES,
                "kinds": ANIME_KINDS,
                "regions": REGIONS,
                "charts": [
                    {"id": "discover", "name": "分类筛选"},
                    {"id": "seasonal", "name": "当季新番"},
                    {"id": "ranking", "name": "排行榜"},
                ],
                "periods": RANKING_PERIODS,
                "sorts": [
                    {"id": "heat", "name": "热度优先"},
                    {"id": "date_desc", "name": "最新播出"},
                    {"id": "date_asc", "name": "最早播出"},
                    {"id": "score", "name": "评分优先"},
                ],
            }
        return {
            "tags": ANIME_TAGS,
            "kinds": ANIME_KINDS,
            "regions": ANIME_REGIONS,
            "charts": [
                {"id": "discover", "name": "分类筛选"},
                {"id": "seasonal", "name": "当季新番"},
                {"id": "ranking", "name": "排行榜"},
            ],
            "periods": RANKING_PERIODS,
            "sorts": [
                {"id": "heat", "name": "热度优先"},
                {"id": "date_desc", "name": "最新播出"},
                {"id": "date_asc", "name": "最早播出"},
                {"id": "rank", "name": "排名优先"},
                {"id": "score", "name": "评分优先"},
            ],
        }

    def _enrich_cards_metadata(self, items: list[dict[str, Any]], media_type: str) -> None:
        """Attach release_status and cached Emby/Jellyfin in_library flags to cards in <2ms."""
        if not items:
            return
        lib_idx = None
        if self.media_server.is_configured():
            try:
                lib_idx = self.media_server.fetch_library_index(force=False)
            except Exception:
                lib_idx = None

        for it in items:
            it["release_status"] = compute_release_status(it, media_type)
            in_lib = False
            if lib_idx:
                tid = str(it.get("tmdb_id") or "").strip()
                bid = str(it.get("bgm_id") or "").strip()
                is_film = media_type == "movie" or it.get("anime_kind") == "movie"
                if is_film:
                    if tid and tid in lib_idx["movies_by_tmdb"]:
                        in_lib = True
                    else:
                        for nm in (it.get("title"), it.get("original_title")):
                            nt = _norm_title(str(nm or ""))
                            if nt and nt in lib_idx["movies_by_title"]:
                                in_lib = True
                                break
                else:
                    if tid and tid in lib_idx["series_by_tmdb"]:
                        in_lib = True
                    elif bid and bid in lib_idx["series_by_bgm"]:
                        in_lib = True
                    else:
                        for nm in (it.get("title"), it.get("original_title")):
                            nt = _norm_title(str(nm or ""))
                            if nt and nt in lib_idx["series_by_title"]:
                                in_lib = True
                                break
            it["in_library"] = in_lib

    def discover(self, media_type: str, params: dict[str, str]) -> dict[str, Any]:
        mt = media_type.lower()
        page = int(params.get("page") or 1)
        if mt in ("movie", "tv"):
            res = self.tmdb.discover_or_chart(
                mt,
                chart=params.get("chart") or "discover",
                period=params.get("period") or "all",
                query=params.get("q") or "",
                genre=params.get("genre") or "",
                region=params.get("region") or "",
                year=params.get("year") or "",
                min_rating=params.get("min_rating") or "",
                sort_by=params.get("sort_by") or "popularity.desc",
                page=page,
            )
            self._enrich_cards_metadata(res.get("items") or [], mt)
            res["filters"] = self.get_filter_options(mt)
            return res

        anime_kind = params.get("anime_kind") or ""
        # Use fast TMDB anime engine (~0.5-1.2s) whenever TMDB is configured (except OVA which uses Bangumi)
        if self.tmdb.is_configured() and anime_kind != "ova":
            res = self.tmdb.discover_anime(
                chart=params.get("chart") or "discover",
                period=params.get("period") or "all",
                query=params.get("q") or "",
                genre=params.get("genre") or "",
                region=params.get("region") or "",
                anime_kind=anime_kind,
                year=params.get("year") or "",
                min_rating=params.get("min_rating") or "",
                sort_by=params.get("sort_by") or "heat",
                page=page,
            )
            self._enrich_cards_metadata(res.get("items") or [], "anime")
            res["filters"] = self.get_filter_options("anime")
            return res

        # Bangumi fallback (OVA or when TMDB API key is unset)
        bgm_region_map = {"JP": "日本", "CN": "中国", "US": "美国", "KR": "韩国", "GB": "欧美", "FR": "欧美", "DE": "欧美"}
        raw_reg = params.get("region") or ""
        res = self.bgm.discover_or_chart(
            chart=params.get("chart") or "discover",
            period=params.get("period") or "all",
            query=params.get("q") or "",
            tag=params.get("tag") or "",
            region=bgm_region_map.get(raw_reg, raw_reg),
            anime_kind=anime_kind,
            year=params.get("year") or "",
            sort_by=params.get("sort_by") or "heat",
            page=page,
        )
        self._enrich_cards_metadata(res.get("items") or [], "anime")
        res["filters"] = self.get_filter_options("anime")
        return res

    def get_detail(self, media_type: str, item_id: str, source: str = "", anime_kind: str = "") -> dict[str, Any]:
        mt = media_type.lower()
        # Strictly follow the card's origin source so posters NEVER change when opening detail/sub
        if source == "bangumi" or (mt == "anime" and source != "tmdb"):
            item = self.bgm.get_detail(item_id)
            item["release_status"] = compute_release_status(item, "anime")
            return item
        tmdb_kind = "movie" if (mt == "movie" or anime_kind == "movie") else "tv"
        item = self.tmdb.get_detail(tmdb_kind, item_id)
        if mt == "anime":
            item["media_type"] = "anime"
            item["anime_kind"] = anime_kind or ("movie" if tmdb_kind == "movie" else "tv")
        item["release_status"] = compute_release_status(item, mt)
        return item

    def get_seasonal_total(self) -> int:
        """Fast cached count of current seasonal anime for instant KPI display."""
        try:
            groups = self.bgm.get_calendar()
            return sum(len(g.get("items") or []) for g in groups)
        except Exception:
            return 0

    def get_anime_calendar(self, weekday: int | None = None) -> list[dict[str, Any]]:
        groups = self.bgm.get_calendar()
        if not groups:
            return groups
        for g in groups:
            if weekday and g.get("weekday_id") != weekday:
                continue
            self._enrich_cards_metadata(g.get("items") or [], "anime")
        return groups
