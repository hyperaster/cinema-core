# -*- coding: utf-8 -*-
"""System settings, template preview, connectivity tests, and overview endpoints."""
from __future__ import annotations

from typing import Any

from app import APP_NAME, APP_VERSION
from app.config import DEFAULT_SETTINGS, sanitize_settings_for_client
from app.core.notify import resolve_ntfy_endpoints, send_ntfy
from app.db import DataStore
from app.mediaserver.emby import MediaServerClient
from app.organizer.templates import build_template_previews, render_target_path
from app.services.discover_service import DiscoverService
from app.services.task_service import TaskService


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
        updated = store.update_settings(body)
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
        path_preview = render_target_path(
            st,
            media_type=str(body.get("media_type") or "movie"),
            anime_kind=str(body.get("anime_kind") or ""),
            title=str(body.get("title") or ""),
            original_title=str(body.get("original_title") or ""),
            year=str(body.get("year") or ""),
            season=int(body.get("season") or 1),
            episode=int(body.get("episode") or 1),
            ext=str(body.get("ext") or "mkv"),
            resolution=str(body.get("resolution") or "1080P"),
            codec=str(body.get("codec") or "HEVC"),
            subgroup=str(body.get("subgroup") or ""),
            tmdb_id=str(body.get("tmdb_id") or ""),
            bgm_id=str(body.get("bgm_id") or ""),
        )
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
        try:
            return 200, ms.test_connection()
        except Exception as e:
            return 200, {"ok": False, "message": str(e)}

    if method == "POST" and path == "/api/settings/test-ntfy":
        st = store.get_settings()
        # Allow testing with unsaved NTFY form values if supplied in request body
        if isinstance(body, dict):
            for k in ("ntfy_host", "ntfy_base", "ntfy_url", "ntfy_topic", "ntfy_token"):
                if k in body and body[k] is not None:
                    st[k] = str(body[k])
        ok, msg = send_ntfy(st, "测试通知", "CINEMA HUB 通知通道工作正常。", force=True)
        return 200, {"ok": ok, "message": msg}

    if method == "GET" and path == "/api/system/status":
        st = store.get_settings()
        indexers = store.list_indexers()
        enabled_idx = [i for i in indexers if i["enabled"]]
        dl_health = tasks.get_downloader_health()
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
