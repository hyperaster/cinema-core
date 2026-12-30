# -*- coding: utf-8 -*-
"""Unified discovery, conflict-free rankings, seasonal calendar, and accurate AIRING/ENDED/UPCOMING status enrichment."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime
import math
import re
import threading
import time
from typing import Any, Callable

from app.core.thumb_cache import PosterThumbCache
from app.db import DataStore
from app.mediaserver.emby import MediaServerClient
from app.metadata.bangumi import ANIME_KINDS, ANIME_REGIONS, ANIME_TAGS, BangumiClient
from app.metadata.tmdb import MOVIE_GENRES, REGIONS, TV_GENRES, TmdbClient

RANKING_PERIODS = [
    {"id": "all", "name": "历史"},
    {"id": "week", "name": "本周"},
    {"id": "month", "name": "本月"},
    {"id": "year", "name": "本年"},
]


def _norm_title(s: str) -> str:
    return re.sub(
        r"[\s\-_·‧・•—~～:：!！?？.,，。'\"“”‘’「」『』【】\[\]()（）]+",
        "",
        (s or "").lower(),
    )


def _parse_date(date_str: str) -> datetime.date | None:
    s = (date_str or "").strip()
    if len(s) < 4:
        return None
    try:
        if len(s) >= 10:
            return datetime.date.fromisoformat(s[:10])
        if len(s) >= 7:
            return datetime.date(int(s[:4]), int(s[5:7]), 1)
        return datetime.date(int(s[:4]), 1, 1)
    except Exception:
        return None


def compute_release_status(item: dict[str, Any], media_type: str, *, is_seasonal: bool = False) -> str:
    """Classify release/broadcast status:
    - Movies / Anime Films: upcoming | theatrical | released
    - TV / Anime Series:    upcoming | airing | ended
    """
    is_film = media_type == "movie" or item.get("anime_kind") == "movie"
    raw_status = str(item.get("status") or "").strip().lower()
    rel_d = _parse_date(str(item.get("release_date") or ""))
    today = datetime.date.today()

    if raw_status in ("planned", "in production", "rumored", "post production"):
        return "upcoming"
    if rel_d is None or rel_d > today:
        return "upcoming"

    if is_film:
        if (today - rel_d).days <= 45:
            return "theatrical"
        return "released"

    # TV & Anime Series: distinguish AIRING vs ENDED accurately
    if raw_status in ("ended", "canceled", "已完结"):
        return "ended"
    if raw_status in ("returning series", "pilot", "连载中"):
        return "airing"
    if is_seasonal:
        return "airing"

    # Bangumi episode-count cadence fallback
    eps = int(item.get("eps") or item.get("number_of_episodes") or 0)
    if eps > 0:
        if (today - rel_d).days >= eps * 7 + 30:
            return "ended"
        return "airing"

    # Conservative date fallback only when TMDB status lookup timed out
    if (today - rel_d).days > 400:
        return "ended"
    return "airing"


class DiscoverService:
    def __init__(
        self,
        store: DataStore,
        media_server: MediaServerClient | None = None,
        thumbs: PosterThumbCache | None = None,
    ):
        self.store = store
        self.tmdb = TmdbClient(store)
        self.bgm = BangumiClient(store)
        self.media_server = media_server or MediaServerClient(store)
        self.thumbs = thumbs
        self._status_inflight_lock = threading.Lock()
        self._status_inflight: set[str] = set()
        self._prefetch_lock = threading.Lock()
        self._prefetch_inflight: set[str] = set()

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
        # Anime channel uses Bangumi natively for accurate per-season entries, OVA/movie coverage & Mikan alignment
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

    def _enrich_tmdb_series_status(self, items: list[dict[str, Any]], *, time_budget_sec: float = 2.5) -> None:
        """Populate real TMDB series status (Returning Series / Ended / Canceled) with 7-day SQLite cache & thread-safe budget."""
        if not items or not self.tmdb.is_configured():
            return

        by_tid: dict[str, list[dict[str, Any]]] = {}
        to_fetch: list[str] = []
        for it in items:
            if it.get("source") != "tmdb" or it.get("media_type") == "movie" or it.get("anime_kind") == "movie":
                continue
            tid = str(it.get("tmdb_id") or "").strip()
            if not tid:
                continue
            cached = self.store.cache_get(f"tmdb_tv_st_v1_{tid}")
            if isinstance(cached, dict):
                if cached.get("status"):
                    it["status"] = cached["status"]
                if cached.get("eps") and not it.get("eps"):
                    it["eps"] = int(cached["eps"])
                continue
            by_tid.setdefault(tid, []).append(it)

        if not by_tid:
            return

        with self._status_inflight_lock:
            for tid in by_tid:
                if tid not in self._status_inflight:
                    self._status_inflight.add(tid)
                    to_fetch.append(tid)

        if not to_fetch:
            return

        def _fetch_one(tid: str) -> tuple[str, str, int]:
            try:
                raw = self.tmdb._get(f"/tv/{tid}", ttl_sec=7 * 86400, timeout=5)
                if isinstance(raw, dict):
                    st = str(raw.get("status") or "")
                    eps = int(raw.get("number_of_episodes") or 0)
                    # Cache both valid status and empty status briefly to avoid repeated stalls
                    ttl = 7 * 86400 if st else 300
                    self.store.cache_set(f"tmdb_tv_st_v1_{tid}", {"status": st, "eps": eps}, ttl_sec=ttl)
                    return tid, st, eps
            except Exception:
                # Short negative cache (3 min) so flaky upstream IDs never stall every page hit
                self.store.cache_set(f"tmdb_tv_st_v1_{tid}", {"status": "", "eps": 0}, ttl_sec=180)
            finally:
                with self._status_inflight_lock:
                    self._status_inflight.discard(tid)
            return tid, "", 0

        deadline = time.monotonic() + time_budget_sec
        pool = ThreadPoolExecutor(max_workers=min(16, len(to_fetch)))
        futs = [pool.submit(_fetch_one, tid) for tid in to_fetch]
        try:
            for fut in as_completed(futs, timeout=max(0.4, deadline - time.monotonic())):
                try:
                    tid, st, eps = fut.result()
                    for it in by_tid.get(tid, ()):
                        if st:
                            it["status"] = st
                        if eps and not it.get("eps"):
                            it["eps"] = eps
                except Exception:
                    pass
        except Exception:
            pass
        finally:
            pool.shutdown(wait=False)

    def _enrich_cards_metadata(self, items: list[dict[str, Any]], media_type: str, *, is_seasonal: bool = False) -> None:
        """Attach real AIRING/ENDED/UPCOMING/RELEASED status and cached Emby/Jellyfin in_library flags."""
        if not items:
            return
        if media_type in ("tv", "anime") and not is_seasonal:
            self._enrich_tmdb_series_status(items, time_budget_sec=2.5)

        lib_idx = None
        if self.media_server.is_configured():
            try:
                lib_idx = self.media_server.fetch_library_index(force=False)
            except Exception:
                lib_idx = None

        for it in items:
            it["release_status"] = compute_release_status(it, media_type, is_seasonal=is_seasonal)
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
                            raw_nm = str(nm or "")
                            nt = _norm_title(raw_nm)
                            base_nm = re.sub(r"\s*(第[一二三四五六七八九十0-9]+[季期部]|Season\s*\d+|S\d{1,2}).*$", "", raw_nm, flags=re.I)
                            nt_base = _norm_title(base_nm)
                            if (nt and nt in lib_idx["series_by_title"]) or (nt_base and nt_base in lib_idx["series_by_title"]):
                                in_lib = True
                                break
            it["in_library"] = in_lib

    def _prewarm_posters(self, items: list[dict[str, Any]], *, limit: int = 36) -> None:
        if not self.thumbs or not items:
            return
        st = self.store.get_settings()
        urls = [str(it.get("poster_url") or "") for it in items if it.get("poster_url")]
        if urls:
            self.thumbs.prewarm_urls(urls, settings=st, limit=limit)

    def _prefetch_bgm_next_page(self, kwargs: dict[str, Any], next_page: int, total_pages: int) -> None:
        if next_page > total_pages or kwargs.get("query"):
            return
        key = f"{next_page}:{kwargs.get('chart')}:{kwargs.get('period')}:{kwargs.get('tag')}:{kwargs.get('region')}:{kwargs.get('anime_kind')}:{kwargs.get('year')}:{kwargs.get('sort_by')}:{kwargs.get('page_size')}"
        with self._prefetch_lock:
            if key in self._prefetch_inflight or len(self._prefetch_inflight) >= 16:
                return
            self._prefetch_inflight.add(key)

        def _bg() -> None:
            try:
                nxt = dict(kwargs)
                nxt["page"] = next_page
                res = self.bgm.discover_or_chart(**nxt)
                self._prewarm_posters(res.get("items") or [], limit=24)
            except Exception:
                pass
            finally:
                with self._prefetch_lock:
                    self._prefetch_inflight.discard(key)

        threading.Thread(target=_bg, name="bgm-prefetch", daemon=True).start()

    @staticmethod
    def _resolve_page_size(params: dict[str, str], default_size: int = 30) -> int:
        raw = str(params.get("page_size") or "").strip()
        if raw.isdigit():
            n = int(raw)
            if n in (20, 30, 50, 80, 100):
                return n
        return default_size if default_size in (30, 50, 80, 100) else 30

    @staticmethod
    def _fetch_tmdb_resized(
        fetch_page: Callable[[int], dict[str, Any]],
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        """Aggregate fixed 20-item TMDB upstream pages concurrently and slice to requested page_size."""
        upstream_size = 20
        max_upstream_pages = 50
        page = max(1, int(page or 1))
        if page_size == upstream_size:
            return fetch_page(page)

        start_idx = (page - 1) * page_size
        end_idx = start_idx + page_size
        first_up = start_idx // upstream_size + 1
        last_up = min(max_upstream_pages, (end_idx - 1) // upstream_size + 1)

        if first_up > max_upstream_pages:
            return {
                "items": [],
                "page": page,
                "total_pages": max(1, math.ceil((max_upstream_pages * upstream_size) / page_size)),
                "total_results": max_upstream_pages * upstream_size,
            }

        # Fetch first page first or all needed pages in parallel (up to 5 pages for page_size=100)
        up_pages = list(range(first_up, last_up + 1))
        page_results: dict[int, dict[str, Any]] = {}
        if len(up_pages) == 1:
            page_results[up_pages[0]] = fetch_page(up_pages[0])
        else:
            with ThreadPoolExecutor(max_workers=min(5, len(up_pages))) as pool:
                fut_map = {pool.submit(fetch_page, p): p for p in up_pages}
                for fut in as_completed(fut_map):
                    p = fut_map[fut]
                    try:
                        page_results[p] = fut.result()
                    except Exception:
                        if p == first_up:
                            raise
                        page_results[p] = {"items": [], "total_pages": 1, "total_results": 0}

        first_res = page_results.get(first_up) or {}
        up_total_pages = max(1, min(max_upstream_pages, int(first_res.get("total_pages") or 1)))
        up_total_results = int(first_res.get("total_results") or 0)
        effective_total = min(up_total_results, up_total_pages * upstream_size)

        combined: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for p in up_pages:
            if p > up_total_pages:
                break
            chunk = (page_results.get(p) or {}).get("items") or []
            for it in chunk:
                k = f"{it.get('source')}:{it.get('tmdb_id') or it.get('bgm_id') or it.get('title')}"
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                combined.append(it)

        local_start = start_idx - (first_up - 1) * upstream_size
        sliced = combined[local_start : local_start + page_size]
        if effective_total == 0 and sliced:
            effective_total = start_idx + len(sliced)
        total_pages = max(1, math.ceil(effective_total / page_size)) if effective_total > 0 else 1
        return {
            "items": sliced,
            "page": min(page, total_pages),
            "total_pages": total_pages,
            "total_results": effective_total,
        }

    def discover(self, media_type: str, params: dict[str, str]) -> dict[str, Any]:
        mt = media_type.lower()
        page = max(1, int(params.get("page") or 1))
        default_ps = int(self.store.get_settings().get("page_size") or 30)
        page_size = self._resolve_page_size(params, default_size=default_ps)
        if mt in ("movie", "tv"):
            res = self._fetch_tmdb_resized(
                lambda up_p: self.tmdb.discover_or_chart(
                    mt,
                    chart=params.get("chart") or "discover",
                    period=params.get("period") or "all",
                    query=params.get("q") or "",
                    genre=params.get("genre") or "",
                    region=params.get("region") or "",
                    year=params.get("year") or "",
                    min_rating=params.get("min_rating") or "",
                    sort_by=params.get("sort_by") or "popularity.desc",
                    page=up_p,
                ),
                page=page,
                page_size=page_size,
            )
            self._enrich_cards_metadata(res.get("items") or [], mt)
            self._prewarm_posters(res.get("items") or [], limit=24)
            res["filters"] = self.get_filter_options(mt)
            res["page_size"] = page_size
            return res

        # Anime channel: Bangumi-native discovery, ranking, seasonal calendar & search
        anime_kind = params.get("anime_kind") or ""
        bgm_region_map = {"JP": "日本", "CN": "中国", "US": "美国", "KR": "韩国", "GB": "欧美", "FR": "欧美", "DE": "欧美"}
        raw_reg = params.get("region") or ""
        bgm_kwargs = {
            "chart": params.get("chart") or "discover",
            "period": params.get("period") or "all",
            "query": params.get("q") or "",
            "tag": params.get("tag") or "",
            "region": bgm_region_map.get(raw_reg, raw_reg),
            "anime_kind": anime_kind,
            "year": params.get("year") or "",
            "min_rating": params.get("min_rating") or "",
            "sort_by": params.get("sort_by") or "heat",
            "page": page,
            "page_size": page_size,
        }
        res = self.bgm.discover_or_chart(**bgm_kwargs)
        items = res.get("items") or []
        self._enrich_cards_metadata(items, "anime")
        self._prewarm_posters(items, limit=min(50, page_size))
        if page < int(res.get("total_pages") or 1):
            self._prefetch_bgm_next_page(bgm_kwargs, page + 1, int(res.get("total_pages") or 1))
        res["filters"] = self.get_filter_options("anime")
        res["page_size"] = page_size
        return res

    def get_detail(self, media_type: str, item_id: str, source: str = "", anime_kind: str = "") -> dict[str, Any]:
        mt = media_type.lower()
        if mt not in ("movie", "tv", "anime"):
            raise ValueError("不支持的媒体频道")
        clean_id = str(item_id or "").strip()
        if not re.fullmatch(r"[0-9]{1,18}", clean_id):
            raise ValueError("无效的条目编号")
        item_id = clean_id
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
        try:
            groups = self.bgm.get_calendar()
            return sum(len(g.get("items") or []) for g in groups)
        except Exception:
            return 0

    def get_anime_calendar(self, weekday: int | None = None) -> list[dict[str, Any]]:
        groups = self.bgm.get_calendar()
        if not groups:
            return groups
        selected = [g for g in groups if not weekday or g.get("weekday_id") == weekday]
        for g in selected:
            g_items = g.get("items") or []
            self._enrich_cards_metadata(g_items, "anime", is_seasonal=True)
            self._prewarm_posters(g_items, limit=24)
        return selected
