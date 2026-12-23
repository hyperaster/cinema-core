# -*- coding: utf-8 -*-
"""Unified subscription polling engine for TV series and Anime (RSS + routed indexers)."""
from __future__ import annotations

import re
import time
from typing import Any

from app.core.notify import send_ntfy
from app.db import DataStore
from app.indexers.base import TorrentResult
from app.indexers.matcher import filter_and_sort_results
from app.indexers.registry import IndexerRegistry
from app.indexers.rss_adapter import RssIndexer
from app.organizer.parser import extract_season_episode
from app.services.task_service import TaskService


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
    def __init__(self, store: DataStore, indexers: IndexerRegistry, tasks: TaskService):
        self.store = store
        self.indexers = indexers
        self.tasks = tasks

    def _fetch_candidates(self, sub: dict[str, Any]) -> list[TorrentResult]:
        st = self.store.get_settings()
        proxy_url = str(st.get("proxy_url") or "").strip() if st.get("proxy_enabled") else ""

        # Mode A: Dedicated RSS URL (Ani-RSS / Mikan / DMHY subgroup feed)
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
            raw_items = adapter.search("", media_type=sub["media_type"], limit=60)
            excludes = st.get("global_exclude_keywords") or []
            return filter_and_sort_results(
                raw_items,
                exclude_keywords=excludes if isinstance(excludes, list) else [],
                prefer_pack=False,
            )

        # Mode B: Routed channel indexers via bilingual smart search
        res = self.indexers.smart_search_media(
            media_type=sub["media_type"],
            title=sub["title"],
            original_title=sub.get("original_title") or "",
            year=sub.get("year") or "",
            season=int(sub.get("season") or 1),
            anime_kind=sub.get("anime_kind") or "",
        )
        idx_ids = set(sub.get("indexer_ids") or [])
        out: list[TorrentResult] = []
        for r in res.get("results") or []:
            if idx_ids and int(r.get("indexer_id") or 0) not in idx_ids:
                continue
            out.append(TorrentResult(**r))
        return out

    def check_subscription(self, sub_id: int) -> dict[str, Any]:
        st = self.store.get_settings()
        stalled_days = int(st.get("stalled_days") or 14)
        sub = self.store.get_subscription(sub_id, stalled_days=stalled_days)
        if not sub:
            raise ValueError("订阅记录不存在")

        now = int(time.time())
        candidates = self._fetch_candidates(sub)

        subgroup = str(sub.get("subgroup") or "").strip()
        inc_rules = list(sub.get("include_rules") or [])
        exc_rules = list(sub.get("exclude_rules") or [])
        dispatched_eps = self.store.list_dispatched_episodes(sub_id)
        target_season = int(sub.get("season") or 1)
        ep_offset = int(sub.get("episode_offset") or 0)
        cur_ep = int(sub.get("current_episode") or 0)
        total_ep = int(sub.get("total_episodes") or 0)
        is_film_kind = sub["media_type"] == "anime" and sub["anime_kind"] == "movie"

        # Group highest-scored candidate per episode number
        best_by_ep: dict[int, TorrentResult] = {}
        sg_norm = subgroup.lower()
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
                ep = 1
            else:
                s_num, ep, is_ova = extract_season_episode(
                    title,
                    default_season=target_season,
                    episode_offset=ep_offset,
                )
                if ep is None or ep <= 0:
                    continue
                if sub["anime_kind"] != "ova" and is_ova:
                    continue
                if sub["anime_kind"] != "ova" and s_num != target_season:
                    continue
                if ep <= cur_ep:
                    continue
                if total_ep > 0 and ep > total_ep:
                    continue
                if (target_season, ep) in dispatched_eps:
                    continue

            prev = best_by_ep.get(ep)
            if prev is None or item.score > prev.score:
                best_by_ep[ep] = item

        dispatched_tasks: list[dict[str, Any]] = []
        max_ep = cur_ep
        for ep in sorted(best_by_ep.keys()):
            tor = best_by_ep[ep]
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
                    "episode_offset": ep_offset,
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
            dispatched_tasks.append(task)
            if ep > max_ep:
                max_ep = ep

        patch: dict[str, Any] = {"last_checked_at": now}
        if dispatched_tasks:
            patch["current_episode"] = max_ep
            patch["last_episode_at"] = now
            if is_film_kind or (total_ep > 0 and max_ep >= total_ep):
                patch["status"] = "completed"
                patch["enabled"] = False

        updated = self.store.update_subscription(sub_id, patch)

        if dispatched_tasks and st.get("ntfy_enabled"):
            eps_label = ", ".join(f"E{t['episode']:02d}" for t in dispatched_tasks[:6])
            send_ntfy(
                st,
                f"追更命中: {sub['title']}",
                f"频道: {sub['media_type'].upper()}\n推送集数: {eps_label}\n进度: {updated['current_episode']}/{updated['total_episodes'] or '?'}",
            )

        return {
            "subscription": updated,
            "candidates": len(candidates),
            "dispatched": len(dispatched_tasks),
            "tasks": dispatched_tasks,
        }

    def poll_all_active(self, *, media_type: str = "", force: bool = False) -> dict[str, Any]:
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
