# -*- coding: utf-8 -*-
"""Unified discovery, charts, calendar, and detail service for Movie, TV, and Anime channels."""
from __future__ import annotations

from typing import Any

from app.db import DataStore
from app.metadata.bangumi import ANIME_KINDS, ANIME_TAGS, BangumiClient
from app.metadata.tmdb import MOVIE_GENRES, REGIONS, TV_GENRES, TmdbClient


class DiscoverService:
    def __init__(self, store: DataStore):
        self.store = store
        self.tmdb = TmdbClient(store)
        self.bgm = BangumiClient(store)

    def get_filter_options(self, media_type: str) -> dict[str, Any]:
        if media_type == "movie":
            return {
                "genres": MOVIE_GENRES,
                "regions": REGIONS,
                "charts": [
                    {"id": "discover", "name": "分类筛选"},
                    {"id": "trending", "name": "本周趋势"},
                    {"id": "top_rated", "name": "口碑高分"},
                    {"id": "now_playing", "name": "近期热映"},
                    {"id": "upcoming", "name": "即将上映"},
                ],
                "sorts": [
                    {"id": "popularity.desc", "name": "热度优先"},
                    {"id": "vote_average.desc", "name": "评分优先"},
                    {"id": "primary_release_date.desc", "name": "最新上映"},
                ],
            }
        if media_type == "tv":
            return {
                "genres": TV_GENRES,
                "regions": REGIONS,
                "charts": [
                    {"id": "discover", "name": "分类筛选"},
                    {"id": "trending", "name": "本周趋势"},
                    {"id": "top_rated", "name": "高分剧集"},
                    {"id": "now_playing", "name": "正在热播"},
                ],
                "sorts": [
                    {"id": "popularity.desc", "name": "热度优先"},
                    {"id": "vote_average.desc", "name": "评分优先"},
                    {"id": "first_air_date.desc", "name": "最新开播"},
                ],
            }
        return {
            "tags": ANIME_TAGS,
            "kinds": ANIME_KINDS,
            "charts": [
                {"id": "discover", "name": "分类筛选"},
                {"id": "heat", "name": "热门番剧"},
                {"id": "rank", "name": "综合排行"},
                {"id": "score", "name": "高分精选"},
            ],
            "sorts": [
                {"id": "heat", "name": "热度优先"},
                {"id": "rank", "name": "排名优先"},
                {"id": "score", "name": "评分优先"},
            ],
        }

    def discover(self, media_type: str, params: dict[str, str]) -> dict[str, Any]:
        mt = media_type.lower()
        page = int(params.get("page") or 1)
        if mt in ("movie", "tv"):
            res = self.tmdb.discover_or_chart(
                mt,
                chart=params.get("chart") or "discover",
                query=params.get("q") or "",
                genre=params.get("genre") or "",
                region=params.get("region") or "",
                year=params.get("year") or "",
                min_rating=params.get("min_rating") or "",
                sort_by=params.get("sort_by") or "popularity.desc",
                page=page,
            )
            res["filters"] = self.get_filter_options(mt)
            return res

        res = self.bgm.discover_or_chart(
            chart=params.get("chart") or "discover",
            query=params.get("q") or "",
            tag=params.get("tag") or "",
            anime_kind=params.get("anime_kind") or "",
            year=params.get("year") or "",
            sort_by=params.get("sort_by") or "heat",
            page=page,
        )
        res["filters"] = self.get_filter_options("anime")
        return res

    def get_detail(self, media_type: str, item_id: str, source: str = "") -> dict[str, Any]:
        mt = media_type.lower()
        if source == "bangumi" or (mt == "anime" and source != "tmdb"):
            return self.bgm.get_detail(item_id)
        return self.tmdb.get_detail("movie" if mt == "movie" else "tv", item_id)

    def get_anime_calendar(self) -> list[dict[str, Any]]:
        return self.bgm.get_calendar()
