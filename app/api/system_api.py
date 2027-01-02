# -*- coding: utf-8 -*-
"""System settings, template preview, connectivity tests, and overview endpoints."""
from __future__ import annotations

import os
from typing import Any

from app import APP_NAME, APP_VERSION
from app.config import (
    DEFAULT_SETTINGS,
    SECRET_SETTING_KEYS,
    is_secret_placeholder,
    sanitize_settings_for_client,
)
from app.core.notify import resolve_ntfy_endpoints, send_notification
from app.db import DataStore
from app.mediaserver.emby import MediaServerClient
from app.organizer import templates as organizer_templates
from app.organizer.templates import build_template_previews, render_target_path
from app.services.discover_service import DiscoverService
from app.services.task_service import TaskService


def _filter_settings_patch(body: dict[str, Any]) -> dict[str, Any]:
    """Translate client secret-echo semantics before persisting settings."""
    patch = dict(body)
    for key in SECRET_SETTING_KEYS:
        if patch.get(f"clear_{key}"):
            patch[key] = ""
            continue
        if key not in patch:
            continue
        val = patch[key]
        # Blank or redacted echo values must never overwrite an existing saved secret.
        if val is None or (isinstance(val, str) and (not val.strip() or is_secret_placeholder(val))):
            patch.pop(key, None)
    return patch


def _build_media_server_override(store: DataStore, body: dict[str, Any]) -> dict[str, Any]:
    """Build unsaved draft override from request body; blank key falls back to saved key unless cleared."""
    override: dict[str, Any] = {}
    for k in ("media_server_type", "media_server_url", "media_server_api_key"):
        if k in body and body[k] is not None:
            raw_val = str(body[k] or "").strip()
            if k == "media_server_api_key" and is_secret_placeholder(raw_val):
                raw_val = ""
            override[k] = raw_val
    clear_key = bool(body.get("clear_media_server_api_key"))
    if "media_server_api_key" not in override and clear_key:
        override["media_server_api_key"] = ""
    if not override.get("media_server_api_key") and not clear_key:
        st = store.get_settings()
        saved_key = str(st.get("media_server_api_key") or "").strip()
        if saved_key:
            override["media_server_api_key"] = saved_key
    return override


def handle_system(
    method: str,
    path: str,
    body: dict[str, Any],
    store: DataStore,
    discover: DiscoverService,
    tasks: TaskService,
    media_server: MediaServerClient | None = None,
    *,
    is_admin: bool = False,
) -> tuple[int, dict[str, Any]]:
    if method == "GET" and path == "/api/settings":
        st = store.get_settings()
        return 200, {
            "settings": sanitize_settings_for_client(st, include_secrets=is_admin),
            "previews": build_template_previews(st),
        }

    if method == "PUT" and path == "/api/settings":
        updated = store.update_settings(_filter_settings_patch(body))
        return 200, {
            "settings": sanitize_settings_for_client(updated, include_secrets=is_admin),
            "previews": build_template_previews(updated),
        }

    if method == "POST" and path == "/api/settings/preview-templates":
        merged = store.get_settings()
        merged.update(body)
        return 200, {"previews": build_template_previews(merged)}

    if method == "POST" and path == "/api/settings/preview-item-path":
        st = store.get_settings()
        media_type = str(body.get("media_type") or "movie")
        anime_kind = str(body.get("anime_kind") or "")
        mt = media_type.strip().lower()
        ak = anime_kind.strip().lower()
        render_kwargs: dict[str, Any] = {
            "media_type": media_type,
            "anime_kind": anime_kind,
            "title": str(body.get("title") or ""),
            "original_title": str(body.get("original_title") or ""),
            "year": str(body.get("year") or ""),
            "season": int(body.get("season") or 1),
            "episode": int(body.get("episode") or 1),
            "ext": str(body.get("ext") or "mkv"),
            "resolution": str(body.get("resolution") or "1080P"),
            "codec": str(body.get("codec") or "HEVC"),
            "subgroup": str(body.get("subgroup") or ""),
            "tmdb_id": str(body.get("tmdb_id") or ""),
            "bgm_id": str(body.get("bgm_id") or ""),
        }
        if mt != "movie" and not (mt == "anime" and ak == "movie"):
            existing_dir = ""
            try:
                resolver = getattr(organizer_templates, "resolve_existing_series_dir", None)
                if callable(resolver):
                    root_key, _ = organizer_templates.select_root_and_template(
                        mt,
                        ak,
                        split_naming_templates=bool(st.get("split_naming_templates", False)),
                    )
                    root_dir = str(st.get(root_key) or "").strip().rstrip("/")
                    existing_dir = str(
                        resolver(
                            root_dir,
                            original_title=str(body.get("original_title") or ""),
                            title=str(body.get("title") or ""),
                            year=str(body.get("year") or ""),
                            tmdb_id=str(body.get("tmdb_id") or ""),
                            bgm_id=str(body.get("bgm_id") or ""),
                            media_server=media_server or getattr(discover, "media_server", None),
                        )
                        or ""
                    )
            except Exception:
                existing_dir = ""
            render_kwargs["existing_series_dir"] = existing_dir
        try:
            path_preview = render_target_path(st, **render_kwargs)
        except Exception:
            if "existing_series_dir" not in render_kwargs:
                raise
            render_kwargs.pop("existing_series_dir", None)
            path_preview = render_target_path(st, **render_kwargs)
        return 200, {"path": path_preview}

    if method == "POST" and path == "/api/settings/test-qb":
        try:
            return 200, tasks.test_qb()
        except Exception as e:
            return 200, {"ok": False, "message": str(e)}

    if method == "POST" and path == "/api/settings/test-tmdb":
        try:
            return 200, discover.tmdb.test_connection()
        except Exception as e:
            return 200, {"ok": False, "message": str(e)}

    if method == "POST" and path == "/api/settings/test-bgm":
        try:
            return 200, discover.bgm.test_connection()
        except Exception as e:
            return 200, {"ok": False, "message": str(e)}

    if method == "POST" and path == "/api/settings/test-media-server":
        ms = media_server or MediaServerClient(store)
        override = _build_media_server_override(store, body) if isinstance(body, dict) and body else {}
        try:
            return 200, ms.test_connection(override=override or None)
        except Exception as e:
            return 200, {"ok": False, "message": str(e)}

    if path == "/api/settings/media-server/libraries" and method in ("GET", "POST"):
        ms = media_server or MediaServerClient(store)
        override = _build_media_server_override(store, body) if method == "POST" and isinstance(body, dict) else {}
        try:
            libs = ms.list_libraries(override=override or None)
            return 200, {"ok": True, "libraries": libs}
        except Exception as e:
            return 200, {"ok": False, "libraries": [], "message": str(e)}

    if method == "POST" and path == "/api/settings/media-server/refresh":
        ms = media_server or MediaServerClient(store)
        try:
            ms.trigger_library_refresh()
            return 200, {"ok": True, "message": "已触发媒体库扫描刷新"}
        except Exception as e:
            return 200, {"ok": False, "message": str(e)}

    if method == "POST" and path in ("/api/settings/test-ntfy", "/api/ntfy/test"):
        st = store.get_settings()
        # Allow testing with unsaved NTFY / Email form values if supplied in request body
        if isinstance(body, dict):
            if "notify_channel" in body and body["notify_channel"] is not None:
                ch = str(body["notify_channel"]).strip().lower()
                st["notify_channel"] = ch if ch in ("ntfy", "email") else "ntfy"
            for k in (
                "ntfy_host",
                "ntfy_base",
                "ntfy_topic",
                "ntfy_token",
                "mail_to",
                "mail_relay_host",
                "mail_from",
                "mail_security",
                "mail_username",
                "mail_password",
                "mail_subject_prefix",
            ):
                if k in body and body[k] is not None:
                    if k in ("ntfy_token", "mail_password"):
                        raw_secret = str(body[k])
                        # Blank or redacted secret echoes must keep using the saved secret unless cleared.
                        if body.get(f"clear_{k}"):
                            st[k] = ""
                        elif raw_secret.strip() and not is_secret_placeholder(raw_secret):
                            st[k] = raw_secret if k == "mail_password" else raw_secret.strip()
                        continue
                    st[k] = str(body[k])
        ok, msg = send_notification(st, "测试通知", "CINEMA HUB 通知通道工作正常。", force=True)
        return 200, {"ok": ok, "message": msg}

    if method == "GET" and path == "/api/system/status":
        st = store.get_settings()
        indexers = store.list_indexers()
        enabled_idx = [i for i in indexers if i["enabled"]]
        dl_health = tasks.get_downloader_health()
        notify_channel = str(st.get("notify_channel") or "ntfy").strip().lower()
        if notify_channel == "email":
            relay = str(st.get("mail_relay_host") or "").strip() or os.environ.get("MAIL_RELAY_HOST", "").strip()
            ntfy_ready = bool(st.get("ntfy_enabled") and str(st.get("mail_to") or "").strip() and relay)
        else:
            ntfy_ready = bool(st.get("ntfy_enabled") and resolve_ntfy_endpoints(st) and str(st.get("ntfy_topic") or "").strip())
        return 200, {
            "app": APP_NAME,
            "version": APP_VERSION,
            "qb_configured": bool(str(st.get("qb_url") or "").strip()),
            "downloader_healthy": dl_health["healthy"],
            "downloader_error": dl_health["error"],
            "downloader_checked_at": dl_health["checked_at"],
            "tmdb_configured": bool(str(st.get("tmdb_api_key") or "").strip()),
            "proxy_enabled": bool(st.get("proxy_enabled") and str(st.get("proxy_url") or "").strip()),
            "ntfy_enabled": ntfy_ready,
            "notify_channel": notify_channel,
            "media_server_configured": bool(
                str(st.get("media_server_url") or "").strip() and str(st.get("media_server_api_key") or "").strip()
            ),
            "inventory_monitor_enabled": bool(st.get("inventory_monitor_enabled", True)),
            "qb_auto_delete_completed": bool(st.get("qb_auto_delete_completed", True)),
            "auto_delete_organized_task": bool(st.get("auto_delete_organized_task", False)),
            "qb_tag_movie": str(st.get("qb_tag_movie") or DEFAULT_SETTINGS["qb_tag_movie"]),
            "qb_tag_tv": str(st.get("qb_tag_tv") or DEFAULT_SETTINGS["qb_tag_tv"]),
            "qb_tag_anime": str(st.get("qb_tag_anime") or DEFAULT_SETTINGS["qb_tag_anime"]),
            "emby_lib_movie": str(st.get("emby_lib_movie") or ""),
            "emby_lib_tv": str(st.get("emby_lib_tv") or ""),
            "emby_lib_anime": str(st.get("emby_lib_anime") or ""),
            "browse_layout": str(st.get("browse_layout") or "pagination"),
            "card_density": str(st.get("card_density") or "standard"),
            "page_size": int(st.get("page_size") or 30),
            "indexers_total": len(indexers),
            "indexers_enabled": len(enabled_idx),
            "default_templates": {
                "tpl_unified": DEFAULT_SETTINGS["tpl_unified"],
                "tpl_movie": DEFAULT_SETTINGS["tpl_movie"],
                "tpl_tv": DEFAULT_SETTINGS["tpl_tv"],
                "tpl_anime_tv": DEFAULT_SETTINGS["tpl_anime_tv"],
                "tpl_series": DEFAULT_SETTINGS["tpl_series"],
                "tpl_ova": DEFAULT_SETTINGS["tpl_ova"],
            },
        }

    return 404, {"error": "接口不存在"}
