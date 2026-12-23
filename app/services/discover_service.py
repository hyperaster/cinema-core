# -*- coding: utf-8 -*-
"""Unified discovery, period rankings, seasonal calendar with official posters, and detail service."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import time
from typing import Any

from app.db import DataStore
from app.metadata.bangumi import ANIME_KINDS, ANIME_TAGS, BangumiClient
from app.metadata.tmdb import MOVIE_GENRES, REGIONS, TV_GENRES, TmdbClient

RANKING_PERIODS = [
    {"id": "week", "name": "本周"},
    {"id": "month", "name": "本月"},
    {"id": "year", "name": "本年"},
    {"id": "all", "name": "历史"},
]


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
        return {
            "tags": ANIME_TAGS,
            "kinds": ANIME_KINDS,
            "charts": [
                {"id": "discover", "name": "分类筛选"},
                {"id": "seasonal", "name": "当季新番"},
                {"id": "ranking", "name": "排行榜"},
            ],
            "periods": RANKING_PERIODS,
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
                period=params.get("period") or "week",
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
            period=params.get("period") or "week",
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
            item = self.bgm.get_detail(item_id)
            if self.tmdb.is_configured():
                matched = self.tmdb.find_official_anime_poster(
                    bgm_id=str(item.get("bgm_id") or item_id),
                    title=str(item.get("title") or ""),
                    original_title=str(item.get("original_title") or ""),
                    anime_kind=str(item.get("anime_kind") or "tv"),
                )
                if matched.get("poster_url"):
                    item["poster_url"] = matched["poster_url"]
                if matched.get("tmdb_id") and not item.get("tmdb_id"):
                    item["tmdb_id"] = matched["tmdb_id"]
            return item
        return self.tmdb.get_detail("movie" if mt == "movie" else "tv", item_id)

    def _enrich_items_with_official_posters(self, items: list[dict[str, Any]], *, time_budget_sec: float = 3.5) -> None:
        if not items or not self.tmdb.is_configured():
            return

        # Apply already-cached TMDB posters instantaneously first
        uncached: list[dict[str, Any]] = []
        for it in items:
            bid = str(it.get("bgm_id") or "")
            if not bid:
                continue
            cached = self.store.cache_get(f"tmdb_bgm_poster_v1_{bid}")
            if isinstance(cached, dict):
                if cached.get("poster_url"):
                    it["poster_url"] = cached["poster_url"]
                if cached.get("tmdb_id") and not it.get("tmdb_id"):
                    it["tmdb_id"] = cached["tmdb_id"]
            else:
                uncached.append(it)

        if not uncached:
            return

        def _work(it: dict[str, Any]) -> None:
            bid = str(it.get("bgm_id") or "")
            if not bid:
                return
            try:
                matched = self.tmdb.find_official_anime_poster(
                    bgm_id=bid,
                    title=str(it.get("title") or ""),
                    original_title=str(it.get("original_title") or ""),
                    anime_kind=str(it.get("anime_kind") or "tv"),
                )
                if matched.get("poster_url"):
                    it["poster_url"] = matched["poster_url"]
                if matched.get("tmdb_id") and not it.get("tmdb_id"):
                    it["tmdb_id"] = matched["tmdb_id"]
            except Exception:
                pass

        # Fetch within strict time budget so requests never stall/timeout; warm leftovers in background
        deadline = time.monotonic() + time_budget_sec
        pool = ThreadPoolExecutor(max_workers=6)
        futs = [pool.submit(_work, it) for it in uncached]
        try:
            for fut in as_completed(futs, timeout=max(0.5, deadline - time.monotonic())):
                try:
                    fut.result()
                except Exception:
                    pass
        except Exception:
            pass
        finally:
            pool.shutdown(wait=False)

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
        targets: list[dict[str, Any]] = []
        for g in groups:
            if weekday and g.get("weekday_id") != weekday:
                continue
            targets.extend(g.get("items") or [])
        if targets:
            self._enrich_items_with_official_posters(targets, time_budget_sec=3.5)
        return groups
