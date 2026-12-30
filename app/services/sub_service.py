# -*- coding: utf-8 -*-
"""Unified subscription polling, Movie release monitoring, Emby/Jellyfin library sync, and episode count resolver."""
from __future__ import annotations

import re
import threading
import time
import logging
from dataclasses import fields as dataclass_fields
from typing import Any

from app.core.notify import send_ntfy
from app.db import DataStore
from app.indexers.base import TorrentResult
from app.indexers.matcher import filter_and_sort_results
from app.indexers.registry import IndexerRegistry
from app.indexers.rss_adapter import RssIndexer
from app.mediaserver.emby import MediaServerClient
from app.organizer.parser import extract_season_episode
from app.services.discover_service import DiscoverService
from app.services.task_service import TaskService

_TORRENT_FIELDS = frozenset(f.name for f in dataclass_fields(TorrentResult))
logger = logging.getLogger(__name__)


class _ScopedIndexerStore:
    """View of DataStore exposing only selected indexer IDs to IndexerRegistry."""

    def __init__(self, store: DataStore, indexer_ids: set[int]):
        self._store = store
        self._indexer_ids = indexer_ids

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)

    def list_indexers(self, include_secrets: bool = False) -> list[dict[str, Any]]:
        rows = self._store.list_indexers(include_secrets=include_secrets)
        return [row for row in rows if int(row.get("id") or 0) in self._indexer_ids]


def _library_status_fallback(*, configured: bool, summary: str = "") -> dict[str, Any]:
    return {
        "configured": configured,
        "in_library": False,
        "complete": False,
        "caught_up": False,
        "episode_count": 0,
        "episodes": [],
        "missing": [],
        "summary": summary,
    }


def _matches_rules(text: str, patterns: list[str], *, require_all: bool = False) -> bool:
    clean = [p.strip() for p in patterns if p and p.strip()]
    if not clean:
        return True if require_all else False
    results: list[bool] = []
    for pat in clean:
        try:
            hit = bool(re.search(pat, text, re.I))
        except re.error:
            hit = pat.lower() in text.lower()
        results.append(hit)
    return all(results) if require_all else any(results)


class SubscriptionService:
    def __init__(
        self,
        store: DataStore,
        indexers: IndexerRegistry,
        tasks: TaskService,
        discover: DiscoverService | None = None,
        media_server: MediaServerClient | None = None,
    ):
        self.store = store
        self.indexers = indexers
        self.tasks = tasks
        self.discover = discover or DiscoverService(store)
        self.media_server = media_server or MediaServerClient(store)
        self._poll_lock = threading.Lock()

    def resolve_accurate_total_episodes(self, sub: dict[str, Any], *, force_bangumi: bool = False) -> int:
        """Resolve accurate total_episodes: Bangumi single-season FIRST for anime, TMDB for TV/fallback."""
        mt = str(sub.get("media_type") or "").lower()
        ak = str(sub.get("anime_kind") or "").lower()
        if mt == "movie" or (mt == "anime" and ak == "movie"):
            return 1
        existing = int(sub.get("total_episodes") or 0)
        bgm_id = str(sub.get("bgm_id") or "").strip()

        # 1. For Anime with Bangumi ID: Bangumi single-season episode count is the authoritative source
        if mt == "anime" and bgm_id and (force_bangumi or existing <= 0):
            try:
                info = self.discover.bgm.get_subject_episode_info(bgm_id)
                cnt = int(info.get("total") or 0)
                if cnt > 0:
                    return cnt
            except Exception:
                pass

        if existing > 0:
            return existing

        season_num = max(1, int(sub.get("season") or 1))
        tmdb_id = str(sub.get("tmdb_id") or "").strip()

        # 2. Try TMDB season episode count (exact season match only when season > 1 to avoid merged-cour mismatch)
        if tmdb_id and self.discover.tmdb.is_configured():
            try:
                detail = self.discover.tmdb.get_detail("tv", tmdb_id)
                seasons = detail.get("seasons") or []
                for s in seasons:
                    if int(s.get("season_number") or 0) == season_num and int(s.get("episode_count") or 0) > 0:
                        return int(s["episode_count"])
                if season_num == 1 and len(seasons) == 1 and int(seasons[0].get("episode_count") or 0) > 0:
                    return int(seasons[0]["episode_count"])
            except Exception:
                pass

        # 3. Final Bangumi fallback if not tried yet
        if bgm_id:
            try:
                cnt = self.discover.bgm.get_total_episodes(bgm_id)
                if cnt > 0:
                    return cnt
            except Exception:
                pass

        return 0

    def _get_aired_episodes(self, sub: dict[str, Any]) -> int:
        mt = str(sub.get("media_type") or "").lower()
        bgm_id = str(sub.get("bgm_id") or "").strip()
        if mt == "anime" and bgm_id:
            try:
                info = self.discover.bgm.get_subject_episode_info(bgm_id)
                return int(info.get("aired") or 0)
            except Exception:
                return 0
        return 0

    def create_with_enrichment(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Create subscription, resolving Bangumi-aligned total_episodes & checking Emby/Jellyfin."""
        p = dict(payload)
        if str(p.get("media_type") or "").lower() != "movie" and int(p.get("total_episodes") or 0) <= 0:
            resolved = self.resolve_accurate_total_episodes(p, force_bangumi=True)
            if resolved > 0:
                p["total_episodes"] = resolved
        created = self.store.create_subscription(p)
        if self.media_server.is_configured():
            try:
                aired = self._get_aired_episodes(created)
                lib = self.media_server.inspect_subscription(created, aired_episodes=aired)
                created["library_status"] = lib
                patch: dict[str, Any] = {}
                if lib.get("episode_count", 0) > int(created.get("current_episode") or 0):
                    patch["current_episode"] = int(lib["episode_count"])
                if lib.get("complete") and created.get("status") != "completed":
                    patch["status"] = "completed"
                    patch["enabled"] = False
                if patch:
                    created = self.store.update_subscription(created["id"], patch)
                    created["library_status"] = lib
            except Exception:
                pass
        return created

    def attach_library_status(self, subs: list[dict[str, Any]], *, force: bool = False) -> list[dict[str, Any]]:
        """Attach Emby/Jellyfin library presence & Bangumi-aligned completeness info to subscriptions."""
        from concurrent.futures import ThreadPoolExecutor

        if not subs:
            return subs

        def _apply_fallback(summary: str = "", *, configured: bool) -> None:
            for s in subs:
                try:
                    s["library_status"] = _library_status_fallback(configured=configured, summary=summary)
                except Exception:
                    pass

        try:
            configured = bool(self.media_server.is_configured())
        except Exception as e:
            logger.warning("媒体服务器配置检测失败: %s", e)
            configured = False

        if not configured:
            _apply_fallback(configured=False)
            return subs

        try:
            index = self.media_server.fetch_library_index(force=force)
        except Exception as e:
            logger.warning("媒体库查询失败: %s", e)
            _apply_fallback(f"媒体库查询失败: {str(e)[:40]}", configured=True)
            return subs

        # Pre-fetch Bangumi episode info concurrently (cached 6h) so list loads quickly.
        # Any external-service failure or timeout is tolerated; fall back to 0 aired episodes.
        aired_map: dict[str, int] = {}
        try:
            bgm_ids = list({
                str(s.get("bgm_id") or "").strip()
                for s in subs
                if isinstance(s, dict) and s.get("media_type") == "anime" and s.get("bgm_id")
            })
            if bgm_ids:
                with ThreadPoolExecutor(max_workers=min(4, len(bgm_ids))) as pool:
                    futs: dict[Any, str] = {}
                    for bid in bgm_ids:
                        try:
                            futs[pool.submit(self.discover.bgm.get_subject_episode_info, bid)] = bid
                        except Exception as e:
                            logger.warning("Bangumi 元数据抓取提交失败 (%s): %s", bid, e)
                            aired_map[bid] = 0
                    for fut, bid in futs.items():
                        try:
                            aired_map[bid] = int((fut.result() or {}).get("aired") or 0)
                        except Exception as e:
                            logger.warning("Bangumi 元数据抓取失败 (%s): %s", bid, e)
                            aired_map.setdefault(bid, 0)
        except Exception as e:
            logger.warning("Bangumi 元数据并发抓取失败: %s", e)

        try:
            for s in subs:
                if not isinstance(s, dict):
                    continue
                try:
                    bid = str(s.get("bgm_id") or "").strip()
                    aired = aired_map.get(bid, 0) if s.get("media_type") == "anime" else 0
                    lib = self.media_server.inspect_subscription(s, index=index, aired_episodes=aired)
                    if not isinstance(lib, dict):
                        raise ValueError("媒体库查询返回格式异常")
                    s["library_status"] = lib
                except Exception as e:
                    logger.warning("订阅媒体库状态附加失败 (%s): %s", s.get("id"), e)
                    try:
                        s["library_status"] = _library_status_fallback(
                            configured=True,
                            summary=f"媒体库查询失败: {str(e)[:40]}",
                        )
                    except Exception:
                        pass
        except Exception as e:
            logger.warning("附加媒体库状态整体失败: %s", e)
            for s in subs:
                try:
                    if isinstance(s, dict) and "library_status" not in s:
                        s["library_status"] = _library_status_fallback(configured=True, summary="媒体库查询失败")
                except Exception:
                    pass
        return subs

    def sync_library_progress(self, media_type: str = "") -> dict[str, Any]:
        """Sync every subscription's progress, Bangumi-aligned total_episodes & posters against Emby/Jellyfin."""
        from concurrent.futures import ThreadPoolExecutor

        st = self.store.get_settings()
        stalled_days = int(st.get("stalled_days") or 14)
        subs = self.store.list_subscriptions(media_type=media_type, stalled_days=stalled_days)
        index = self.media_server.fetch_library_index(force=True) if self.media_server.is_configured() else None

        # Pre-fetch Bangumi single-season metadata concurrently so syncing 15+ subs finishes in ~1-2s
        bgm_ids = list({str(s.get("bgm_id") or "").strip() for s in subs if s.get("media_type") == "anime" and s.get("bgm_id")})
        bgm_map: dict[str, dict[str, Any]] = {}
        if bgm_ids:
            with ThreadPoolExecutor(max_workers=min(6, len(bgm_ids))) as pool:
                futs = {pool.submit(self.discover.bgm.get_subject_episode_info, bid): bid for bid in bgm_ids}
                for fut, bid in futs.items():
                    try:
                        bgm_map[bid] = fut.result() or {}
                    except Exception:
                        bgm_map[bid] = {}

        updated_cnt = 0
        resolved_totals = 0
        in_library_cnt = 0
        for s in subs:
            patch: dict[str, Any] = {}
            total = int(s.get("total_episodes") or 0)
            aired = 0

            # Align anime total_episodes and season cover strictly with Bangumi single-season metadata
            if s.get("media_type") == "anime" and s.get("bgm_id"):
                bgm_info = bgm_map.get(str(s["bgm_id"])) or {}
                bgm_total = int(bgm_info.get("total") or 0)
                aired = int(bgm_info.get("aired") or 0)
                if bgm_total > 0 and bgm_total != total:
                    total = bgm_total
                    patch["total_episodes"] = bgm_total
                    resolved_totals += 1
                    s["total_episodes"] = bgm_total
                bgm_poster = str(bgm_info.get("poster_url") or "")
                if bgm_poster and bgm_poster != str(s.get("poster_url") or "").strip():
                    patch["poster_url"] = bgm_poster
                    s["poster_url"] = bgm_poster

            if total <= 0:
                resolved = self.resolve_accurate_total_episodes(s, force_bangumi=True)
                if resolved > 0:
                    total = resolved
                    patch["total_episodes"] = resolved
                    resolved_totals += 1
                    s["total_episodes"] = resolved

            if index is not None:
                try:
                    lib = self.media_server.inspect_subscription(s, index=index, aired_episodes=aired)
                    if lib.get("in_library"):
                        in_library_cnt += 1
                    lib_eps = int(lib.get("episode_count") or 0)
                    cur_eps = int(s.get("current_episode") or 0)
                    # Library sync must only advance progress; never roll back dispatched episode progress
                    # or reset last_episode_at (which would defeat stalled detection).
                    if lib_eps > cur_eps:
                        patch["current_episode"] = lib_eps
                        patch["last_episode_at"] = int(time.time())
                    if lib.get("complete") and s.get("status") != "completed":
                        patch["status"] = "completed"
                        patch["enabled"] = False
                    elif not lib.get("complete") and total > 0 and lib_eps < total and s.get("status") == "completed":
                        patch["status"] = "ongoing"
                        patch["enabled"] = True
                except Exception:
                    pass

            if patch:
                self.store.update_subscription(s["id"], patch)
                updated_cnt += 1

        return {
            "checked": len(subs),
            "updated": updated_cnt,
            "resolved_totals": resolved_totals,
            "in_library": in_library_cnt,
            "media_server_configured": index is not None,
        }

    def _fetch_candidates(self, sub: dict[str, Any]) -> list[TorrentResult]:
        st = self.store.get_settings()
        proxy_url = str(st.get("proxy_url") or "").strip() if st.get("proxy_enabled") else ""

        if sub.get("rss_url"):
            adapter = RssIndexer(
                {
                    "id": 0,
                    "name": sub.get("subgroup") or "订阅 RSS",
                    "rss_url": sub["rss_url"],
                    "use_proxy": bool(proxy_url),
                    "timeout_sec": 25,
                },
                proxy_url=proxy_url,
            )
            raw_items = adapter.search("", media_type=sub["media_type"], limit=80)
            excludes = st.get("global_exclude_keywords") or []
            return filter_and_sort_results(
                raw_items,
                exclude_keywords=excludes if isinstance(excludes, list) else [],
                prefer_pack=False,
                default_season=max(1, int(sub.get("season") or 1)),
            )

        idx_ids = {int(i) for i in (sub.get("indexer_ids") or []) if str(i).strip().isdigit()}
        registry = self.indexers
        if idx_ids:
            registry = IndexerRegistry(_ScopedIndexerStore(self.store, idx_ids))
        res = registry.smart_search_media(
            media_type=sub["media_type"],
            title=sub["title"],
            original_title=sub.get("original_title") or "",
            year=sub.get("year") or "",
            season=max(1, int(sub.get("season") or 1)),
            anime_kind=sub.get("anime_kind") or "",
            season_episode_count=int(sub.get("total_episodes") or 0),
            season_episode_offset=abs(int(sub.get("episode_offset") or 0)),
        )
        out: list[TorrentResult] = []
        for r in res.get("results") or []:
            if idx_ids and int(r.get("indexer_id") or 0) not in idx_ids:
                continue
            out.append(TorrentResult(**{k: v for k, v in r.items() if k in _TORRENT_FIELDS}))
        return out

    def check_subscription(self, sub_id: int) -> dict[str, Any]:
        st = self.store.get_settings()
        stalled_days = int(st.get("stalled_days") or 14)
        sub = self.store.get_subscription(sub_id, stalled_days=stalled_days)
        if not sub:
            raise ValueError("订阅记录不存在")

        now = int(time.time())

        # Resolve missing total_episodes automatically
        total_ep = int(sub.get("total_episodes") or 0)
        if total_ep <= 0:
            resolved = self.resolve_accurate_total_episodes(sub)
            if resolved > 0:
                total_ep = resolved
                sub = self.store.update_subscription(sub_id, {"total_episodes": resolved})

        # Check Emby/Jellyfin library first to avoid duplicate downloads of already-present content
        lib_eps_set: set[int] = set()
        if self.media_server.is_configured():
            try:
                aired = self._get_aired_episodes(sub)
                lib = self.media_server.inspect_subscription(sub, aired_episodes=aired)
                lib_eps_set = set(int(e) for e in (lib.get("episodes") or []))
                if lib.get("complete"):
                    updated = self.store.update_subscription(
                        sub_id,
                        {
                            "current_episode": max(int(sub.get("current_episode") or 0), int(lib.get("episode_count") or 0)),
                            "status": "completed",
                            "enabled": False,
                            "last_checked_at": now,
                        },
                    )
                    return {"subscription": updated, "candidates": 0, "dispatched": 0, "tasks": []}
            except Exception:
                pass

        candidates = self._fetch_candidates(sub)

        # Dedicated Movie release monitoring flow (#9 & Fix 6: reject dead 0-seeder torrents)
        if sub["media_type"] == "movie":
            inc_rules = list(sub.get("include_rules") or [])
            exc_rules = list(sub.get("exclude_rules") or [])
            valid_movies: list[TorrentResult] = []
            for item in candidates:
                title = item.title or ""
                if inc_rules and not _matches_rules(title, inc_rules, require_all=True):
                    continue
                if exc_rules and _matches_rules(title, exc_rules, require_all=False):
                    continue
                # Require active seeders (>= 1) so dead 0-seed fake/stale releases never close a movie subscription
                if int(item.seeders or 0) < 1:
                    continue
                valid_movies.append(item)

            if not valid_movies:
                updated = self.store.update_subscription(sub_id, {"last_checked_at": now})
                return {"subscription": updated, "candidates": len(candidates), "dispatched": 0, "tasks": []}

            valid_movies.sort(
                key=lambda x: (
                    1 if x.resolution in ("2160P", "1080P") else 0,
                    int(x.seeders or 0),
                    int(x.score or 0),
                ),
                reverse=True,
            )
            best = valid_movies[0]

            task = self.tasks.create_download_task(
                {
                    "media_type": "movie",
                    "anime_kind": "",
                    "tmdb_id": sub["tmdb_id"],
                    "bgm_id": "",
                    "subscription_id": sub["id"],
                    "title": sub["title"],
                    "original_title": sub["original_title"],
                    "year": sub["year"],
                    "poster_url": sub["poster_url"],
                    "season": 0,
                    "episode": 1,
                    "episode_offset": 0,
                    "is_season_pack": False,
                    "indexer_id": best.indexer_id,
                    "indexer_name": best.indexer_name,
                    "torrent_name": best.title,
                    "download_url": best.download_url,
                    "magnet_url": best.magnet_url,
                    "info_hash": best.info_hash,
                    "size_bytes": best.size_bytes,
                }
            )
            updated = self.store.update_subscription(
                sub_id,
                {
                    "current_episode": 1,
                    "total_episodes": 1,
                    "status": "completed",
                    "enabled": False,
                    "last_episode_at": now,
                    "last_checked_at": now,
                },
            )
            if st.get("ntfy_enabled"):
                send_ntfy(
                    st,
                    f"电影出源: {sub['title']}",
                    f"来源: {best.indexer_name}\n画质: {best.resolution or 'HD'}\n种子: {best.title[:100]}",
                )
            return {"subscription": updated, "candidates": len(candidates), "dispatched": 1, "tasks": [task]}

        # TV & Anime episode tracking flow (with automatic absolute-episode offset alignment for multi-season anime)
        subgroup = str(sub.get("subgroup") or "").strip()
        inc_rules = list(sub.get("include_rules") or [])
        exc_rules = list(sub.get("exclude_rules") or [])
        dispatched_eps = self.store.list_dispatched_episodes(sub_id)
        target_season = 0 if sub.get("anime_kind") == "ova" else int(sub.get("season") or 1)
        ep_offset = int(sub.get("episode_offset") or 0)
        cur_ep = max(int(sub.get("current_episode") or 0), len(lib_eps_set))
        is_film_kind = sub["media_type"] == "anime" and sub["anime_kind"] == "movie"

        sg_norm = subgroup.lower()
        filtered_items: list[tuple[TorrentResult, int, int | None, bool]] = []
        raw_positive_eps: list[int] = []
        for item in candidates:
            title = item.title or ""
            if sg_norm:
                item_sg = (item.subgroup or "").strip().lower()
                if item_sg != sg_norm and sg_norm not in title.lower():
                    continue
            if inc_rules and not _matches_rules(title, inc_rules, require_all=True):
                continue
            if exc_rules and _matches_rules(title, exc_rules, require_all=False):
                continue
            if is_film_kind:
                filtered_items.append((item, target_season, 1, False))
                continue
            if item.is_pack:
                continue
            s_num, raw_ep, is_ova = extract_season_episode(
                title,
                default_season=target_season,
                episode_offset=0,
            )
            if raw_ep is None or raw_ep <= 0:
                continue
            if sub["anime_kind"] != "ova" and is_ova:
                continue
            # Allow S01 absolute-numbered releases (e.g. S01E29 for Season 2) when raw_ep exceeds single-season total
            is_abs_s1 = (target_season > 1 and s_num == 1 and total_ep > 0 and raw_ep > total_ep)
            if sub["anime_kind"] != "ova" and s_num != target_season and not is_abs_s1:
                continue
            filtered_items.append((item, s_num, raw_ep, is_ova))
            raw_positive_eps.append(raw_ep)

        # Auto-infer negative offset when subgroup uses continuous absolute numbering (e.g. Frieren S2 E29-E38 with total=12)
        eff_offset = ep_offset
        if target_season > 1 and not is_film_kind and eff_offset == 0 and total_ep > 0 and raw_positive_eps:
            min_raw = min(raw_positive_eps)
            if min_raw > total_ep:
                prior_sum = 0
                tmdb_id = str(sub.get("tmdb_id") or "").strip()
                if target_season > 1 and tmdb_id and self.discover.tmdb.is_configured():
                    try:
                        td = self.discover.tmdb.get_detail("tv", tmdb_id)
                        prior_sum = sum(
                            int(s.get("episode_count") or 0)
                            for s in (td.get("seasons") or [])
                            if 0 < int(s.get("season_number") or 0) < target_season
                        )
                    except Exception:
                        prior_sum = 0
                if prior_sum > 0 and 1 <= (min_raw - prior_sum) <= total_ep:
                    eff_offset = -prior_sum
                elif (max(raw_positive_eps) - min_raw) < total_ep:
                    eff_offset = -(min_raw - 1)

        best_by_ep: dict[int, TorrentResult] = {}
        for item, _s_num, raw_ep, _is_ova in filtered_items:
            if raw_ep is None:
                continue
            ep = 1 if is_film_kind else (raw_ep + eff_offset)
            if not is_film_kind:
                if ep <= 0:
                    continue
                if ep in lib_eps_set:
                    continue
                if not lib_eps_set and ep <= cur_ep:
                    continue
                if total_ep > 0 and ep > total_ep:
                    continue
                if (target_season, ep) in dispatched_eps:
                    continue

            prev = best_by_ep.get(ep)
            if prev is None or item.score > prev.score:
                best_by_ep[ep] = item

        dispatched_tasks: list[dict[str, Any]] = []
        dispatch_errors: list[dict[str, Any]] = []
        ordered_eps = sorted(best_by_ep.keys())
        for idx, ep in enumerate(ordered_eps):
            tor = best_by_ep[ep]
            try:
                task = self.tasks.create_download_task(
                    {
                        "media_type": sub["media_type"],
                        "anime_kind": sub["anime_kind"],
                        "tmdb_id": sub["tmdb_id"],
                        "bgm_id": sub["bgm_id"],
                        "subscription_id": sub["id"],
                        "title": sub["title"],
                        "original_title": sub["original_title"],
                        "year": sub["year"],
                        "poster_url": sub["poster_url"],
                        "season": 0 if sub["anime_kind"] == "ova" else target_season,
                        "episode": ep,
                        "episode_offset": eff_offset,
                        "is_season_pack": False,
                        "indexer_id": tor.indexer_id,
                        "indexer_name": tor.indexer_name,
                        "torrent_name": tor.title,
                        "download_url": tor.download_url,
                        "magnet_url": tor.magnet_url,
                        "info_hash": tor.info_hash,
                        "size_bytes": tor.size_bytes,
                    }
                )
            except Exception as e:
                logger.warning(
                    "订阅 %s 第 %s 集推送失败: %s",
                    sub_id,
                    ep,
                    e,
                )
                dispatch_errors.append({"episode": ep, "error": str(e)})
                continue
            dispatched_tasks.append(task)
            # Throttle between batch episode dispatches to avoid upstream torrent host rate limits
            if idx < len(ordered_eps) - 1:
                time.sleep(0.35)

        patch: dict[str, Any] = {"last_checked_at": now}
        if is_film_kind:
            if dispatched_tasks:
                patch["current_episode"] = 1
                patch["last_episode_at"] = now
                patch["status"] = "completed"
                patch["enabled"] = False
        else:
            # Progress/completion are derived from the contiguous set of accounted episodes (library + tasks + current progress),
            # so a single out-of-order final episode can never mark the whole season complete or block backfilling earlier gaps.
            covered_eps: set[int] = set(lib_eps_set)
            if total_ep > 0:
                covered_eps.update(range(1, min(cur_ep, total_ep) + 1))
            else:
                covered_eps.update(range(1, cur_ep + 1))
            covered_eps.update(ep for (season_no, ep) in dispatched_eps if season_no == target_season and ep > 0)
            for task in dispatched_tasks:
                try:
                    covered_eps.add(int(task.get("episode") or 0))
                except (TypeError, ValueError):
                    pass
            if total_ep > 0:
                new_progress = 0
                while new_progress < total_ep and (new_progress + 1) in covered_eps:
                    new_progress += 1
            else:
                new_progress = max(cur_ep, max(covered_eps) if covered_eps else 0)
            if new_progress != int(sub.get("current_episode") or 0):
                patch["current_episode"] = new_progress
            if dispatched_tasks:
                patch["last_episode_at"] = now
            if total_ep > 0 and new_progress >= total_ep and all(e in covered_eps for e in range(1, total_ep + 1)):
                patch["status"] = "completed"
                patch["enabled"] = False

        updated = self.store.update_subscription(sub_id, patch)

        if dispatched_tasks and st.get("ntfy_enabled"):
            eps_label = ", ".join(f"E{t['episode']:02d}" for t in dispatched_tasks[:6])
            send_ntfy(
                st,
                f"订阅命中: {sub['title']}",
                f"频道: {sub['media_type'].upper()}\n字幕组: {subgroup or '默认'}\n推送集数: {eps_label}\n进度: {updated['current_episode']}/{updated['total_episodes'] or '?'}",
            )

        return {
            "subscription": updated,
            "candidates": len(candidates),
            "dispatched": len(dispatched_tasks),
            "tasks": dispatched_tasks,
            "errors": dispatch_errors,
        }

    def poll_all_active(self, *, media_type: str = "", force: bool = False) -> dict[str, Any]:
        if not self._poll_lock.acquire(blocking=False):
            return {"checked": 0, "dispatched": 0, "errors": [], "skipped": True, "message": "已有订阅轮询正在执行"}
        try:
            return self._poll_all_active_locked(media_type=media_type, force=force)
        finally:
            self._poll_lock.release()

    def _poll_all_active_locked(self, *, media_type: str = "", force: bool = False) -> dict[str, Any]:
        st = self.store.get_settings()
        poll_min = int(st.get("sub_poll_minutes") or 30)
        if force:
            targets = self.store.list_subscriptions(
                media_type=media_type,
                status_filter="ongoing",
                stalled_days=int(st.get("stalled_days") or 14),
            )
            targets = [t for t in targets if t["enabled"]]
        else:
            targets = self.store.list_due_subscriptions(poll_minutes=poll_min)
            if media_type:
                targets = [t for t in targets if t["media_type"] == media_type]

        checked = 0
        dispatched = 0
        errors: list[dict[str, Any]] = []
        for sub in targets:
            checked += 1
            try:
                res = self.check_subscription(sub["id"])
                dispatched += int(res.get("dispatched") or 0)
            except Exception as e:
                self.store.update_subscription(sub["id"], {"last_checked_at": int(time.time())})
                errors.append({"id": sub["id"], "title": sub["title"], "error": str(e)})

        return {"checked": checked, "dispatched": dispatched, "errors": errors}
