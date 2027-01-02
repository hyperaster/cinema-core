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
    # Display preferences (aligned with VOICE HUB & READER HUB)
    "browse_layout": "pagination",  # pagination | waterfall
    "card_density": "standard",     # comfortable | standard | compact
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
    "qb_auto_delete_completed": True,
    "qb_tag_movie": "cmhub-ch-movie",
    "qb_tag_tv": "cmhub-ch-tv",
    "qb_tag_anime": "cmhub-ch-anime",
    "auto_delete_organized_task": False,
    # Unified Organizer (download to dedicated dir -> verify -> rename & move to library)
    "organize_overwrite": False,
    "organize_keep_subtitles": True,
    "organize_min_video_mb": 40,
    # Anime BD Extra Policy Matrix (Q6.C)
    "bd_special_policy": "season00",       # season00 | ignore
    "bd_extra_policy": "ignore",           # ignore | extras
    "bd_theme_music_policy": "ignore",     # ignore | theme_music
    # 3 library roots + unified / split naming templates
    "dir_movie": f"{LIBRARY_DIR}/Movies",
    "dir_tv": f"{LIBRARY_DIR}/TV",
    "dir_anime": f"{LIBRARY_DIR}/Anime",
    "split_naming_templates": False,
    "tpl_unified": "{year}-{original_title}/{season_episode}",
    "tpl_movie": "{year}-{original_title}",
    "tpl_tv": "{year}-{original_title}/S{season:02d}E{episode:02d}",
    "tpl_anime_tv": "{year}-{original_title}/S{season:02d}E{episode:02d}",
    "tpl_series": "{year}-{original_title}/S{season:02d}E{episode:02d}",
    "tpl_ova": "{year}-{original_title}/S00E{episode:02d}",
    # Subscription & stalled detection (Phase 2 ready)
    "sub_poll_minutes": 30,
    "stalled_days": 14,
    "global_exclude_keywords": ["720p", "720P", "CAM", "TS", "TC"],
    # Media Server (Emby / Jellyfin) for library presence & episode completeness checks
    "media_server_type": "emby",  # emby | jellyfin
    "media_server_url": "",
    "media_server_api_key": "",
    "inventory_monitor_enabled": True,
    "emby_lib_movie": "",
    "emby_lib_tv": "",
    "emby_lib_anime": "",
    # Notification (NTFY: ntfy_host primary -> ntfy_base fallback | Email SMTP)
    "ntfy_enabled": False,
    "notify_channel": "ntfy",              # ntfy | email
    "ntfy_host": "",
    "ntfy_base": "",
    "ntfy_topic": "",
    "ntfy_token": "",
    "mail_to": "",
    "mail_relay_host": "",
    "mail_from": "",
    "mail_security": "none",               # none | starttls | ssl
    "mail_username": "",
    "mail_password": "",
    "mail_subject_prefix": "[CINEMA HUB]",
}

SECRET_SETTING_KEYS = frozenset({
    "tmdb_api_key",
    "bgm_token",
    "qb_password",
    "media_server_api_key",
    "ntfy_token",
    "mail_password",
})

SECRET_KEEP_SENTINEL = "__KEEP__"
SECRET_PLACEHOLDERS = frozenset({SECRET_KEEP_SENTINEL, "********"})


def is_secret_placeholder(value: Any) -> bool:
    """Return True for explicit keep/redaction markers that must never overwrite a stored secret."""
    return isinstance(value, str) and value.strip() in SECRET_PLACEHOLDERS


def sanitize_settings_for_client(settings: dict[str, Any], *, include_secrets: bool = False) -> dict[str, Any]:
    """Return settings for client; admin callers receive saved secret values except mail_password (always masked)."""
    out = dict(settings)
    for key in SECRET_SETTING_KEYS:
        val = str(out.get(key) or "")
        out[f"{key}_set"] = bool(val)
        if key == "mail_password":
            # Always mask mail_password in API responses regardless of role
            out[key] = ""
        elif not include_secrets:
            out[key] = ""
    out["mail_has_password"] = bool(str(settings.get("mail_password") or ""))
    out["mail_relay_env_configured"] = bool(os.environ.get("MAIL_RELAY_HOST", "").strip())
    out["mail_from_env_configured"] = bool(os.environ.get("MAIL_FROM", "").strip())
    return out
