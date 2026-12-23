# -*- coding: utf-8 -*-
"""Import utility for migrating Ani-RSS ani.v2.json subscriptions into CINEMA HUB."""
from __future__ import annotations

import re
from typing import Any

from app.db import DataStore
from app.metadata.tmdb import TMDB_IMG_BASE

_BGM_ID_RE = re.compile(r"/subject/(\d+)")
_YEAR_IN_TITLE_RE = re.compile(r"\s*\((19\d{2}|20\d{2})\)\s*$")


def import_anirss_entries(store: DataStore, raw_items: Any) -> dict[str, Any]:
    if not isinstance(raw_items, list):
        raise ValueError("导入内容必须为 ANI-RSS 的 JSON 数组格式")

    imported = 0
    skipped = 0
    details: list[dict[str, Any]] = []

    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        raw_title = str(entry.get("title") or "").strip()
        if not raw_title:
            continue

        tmdb = entry.get("tmdb") if isinstance(entry.get("tmdb"), dict) else {}
        tmdb_id = str(tmdb.get("id") or "").strip()
        clean_title = _YEAR_IN_TITLE_RE.sub("", raw_title).strip() or raw_title
        orig_title = str(entry.get("jpTitle") or tmdb.get("originalName") or clean_title).strip()

        date_str = str(tmdb.get("date") or entry.get("releaseDate") or "")
        year = date_str[:4] if len(date_str) >= 4 and date_str[:4].isdigit() else ""
        if not year:
            ym = _YEAR_IN_TITLE_RE.search(raw_title)
            if ym:
                year = ym.group(1)

        bgm_id = ""
        bgm_url = str(entry.get("bgmUrl") or "")
        bm = _BGM_ID_RE.search(bgm_url)
        if bm:
            bgm_id = bm.group(1)

        # Prefer Bangumi native season cover over TMDB series poster so discover/detail/subs stay 100% consistent
        bgm_img = str(entry.get("image") or "").strip()
        if bgm_img.startswith("http://lain.bgm.tv/"):
            bgm_img = "https://" + bgm_img[7:]
        poster_path = str(tmdb.get("posterPath") or "")
        poster_url = bgm_img or (f"{TMDB_IMG_BASE}{poster_path}" if poster_path.startswith("/") else "")

        season = max(1, int(entry.get("season") or 1))
        is_ova = bool(entry.get("ova", False))
        anime_kind = "ova" if is_ova else "tv"
        if is_ova and str(tmdb.get("tmdbType") or "").upper() == "MOVIE":
            anime_kind = "movie"

        total_ep = max(0, int(entry.get("totalEpisodeNumber") or 0))
        cur_ep = max(0, int(entry.get("currentEpisodeNumber") or 0))
        enabled = bool(entry.get("enable", True))
        completed = bool(entry.get("completed", False)) or (total_ep > 0 and cur_ep >= total_ep)
        status = "completed" if completed else ("ongoing" if enabled else "paused")

        existing = store.find_existing_subscription(
            "anime",
            tmdb_id=tmdb_id,
            bgm_id=bgm_id,
            title=clean_title,
            season=season,
        )
        if existing:
            skipped += 1
            details.append({"title": clean_title, "action": "skipped", "reason": "已存在同季订阅"})
            continue

        inc_rules = entry.get("match") if isinstance(entry.get("match"), list) else []
        exc_rules = entry.get("exclude") if isinstance(entry.get("exclude"), list) else []

        last_dl_ms = int(entry.get("lastDownloadTime") or 0)
        last_ep_at = last_dl_ms // 1000 if last_dl_ms > 10_000_000_000 else last_dl_ms

        store.create_subscription(
            {
                "media_type": "anime",
                "anime_kind": anime_kind,
                "tmdb_id": tmdb_id,
                "bgm_id": bgm_id,
                "title": clean_title,
                "original_title": orig_title,
                "year": year,
                "poster_url": poster_url,
                "season": season,
                "total_episodes": total_ep,
                "current_episode": cur_ep,
                "episode_offset": int(entry.get("offset") or 0),
                "status": status,
                "enabled": enabled and status == "ongoing",
                "rss_url": str(entry.get("url") or "").strip(),
                "subgroup": str(entry.get("subgroup") or "").strip(),
                "include_rules": inc_rules,
                "exclude_rules": exc_rules,
                "last_episode_at": last_ep_at,
            }
        )
        imported += 1
        details.append({"title": clean_title, "action": "imported", "reason": anime_kind.upper()})

    return {
        "imported": imported,
        "skipped": skipped,
        "total": len(raw_items),
        "details": details,
    }
