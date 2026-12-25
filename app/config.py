# -*- coding: utf-8 -*-
"""Runtime environment configuration and default settings for CINEMA HUB."""
from __future__ import annotations

import os
from typing import Any

HOST = os.environ.get("CM_HOST", "0.0.0.0")
PORT = int(os.environ.get("CM_PORT", "11040"))
DATA_DIR = os.environ.get("CM_DATA_DIR", "/data")
WEB_DIR = os.environ.get("CM_WEB_DIR", "/app/web")
DOWNLOADS_DIR = os.environ.get("CM_DOWNLOADS_DIR", "/DOWNLOADS")
LIBRARY_DIR = os.environ.get("CM_LIBRARY_DIR", "/LIBRARY")

DEFAULT_SETTINGS: dict[str, Any] = {
    # Display preferences (aligned with VOICE HUB)
    "browse_layout": "pagination",  # pagination | waterfall
    "page_size": 30,                # 30 | 50 | 80 | 100
    # Proxy
    "proxy_enabled": False,
    "proxy_url": "",
    # Metadata providers
    "tmdb_api_key": "",
    "tmdb_language": "zh-CN",
    "tmdb_use_proxy": True,
    "bgm_token": "",
    "bgm_use_proxy": True,
    # Downloader (qbittorrent | transmission | aria2 | deluge)
    "downloader_type": "qbittorrent",
    "qb_url": "",
    "qb_username": "",
    "qb_password": "",
    "qb_category": "cinema-hub",
    "qb_save_root": DOWNLOADS_DIR,
    "qb_remote_root": DOWNLOADS_DIR,
    "qb_poll_interval_sec": 30,
    # Unified Organizer (download to dedicated dir -> verify -> rename & move to library)
    "organize_overwrite": False,
    "organize_keep_subtitles": True,
    "organize_min_video_mb": 40,
    # 3 library roots + 3 unified naming templates (Movie/Anime Film, TV/Anime TV, Anime OVA)
    "dir_movie": f"{LIBRARY_DIR}/Movies",
    "dir_tv": f"{LIBRARY_DIR}/TV",
    "dir_anime": f"{LIBRARY_DIR}/Anime",
    "tpl_movie": "{year}-{original_title}",
    "tpl_series": "{year}-{original_title}/S{season:02d}E{episode:02d}",
    "tpl_ova": "{year}-{original_title}/S00E{episode:02d}",
    # Subscription & stalled detection (Phase 2 ready)
    "sub_poll_minutes": 30,
    "stalled_days": 14,
    "global_exclude_keywords": ["720p", "720P", "CAM", "TS", "HC", "TC"],
    # Media Server (Emby / Jellyfin) for library presence & episode completeness checks
    "media_server_type": "emby",  # emby | jellyfin
    "media_server_url": "",
    "media_server_api_key": "",
    # Notification (NTFY)
    "ntfy_enabled": False,
    "ntfy_url": "",
    "ntfy_topic": "",
    "ntfy_token": "",
}

SECRET_SETTING_KEYS = frozenset({
    "tmdb_api_key",
    "bgm_token",
    "qb_password",
    "media_server_api_key",
    "ntfy_token",
})


def sanitize_settings_for_client(settings: dict[str, Any]) -> dict[str, Any]:
    """Return settings with secret fields masked if populated."""
    out = dict(settings)
    for key in SECRET_SETTING_KEYS:
        val = str(out.get(key) or "")
        out[f"{key}_set"] = bool(val)
        out[key] = ""
    return out
