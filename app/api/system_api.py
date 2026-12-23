# -*- coding: utf-8 -*-
"""System settings, template preview, connectivity tests, and overview endpoints."""
from __future__ import annotations

from typing import Any

from app import APP_NAME, APP_VERSION
from app.config import sanitize_settings_for_client
from app.core.notify import send_ntfy
from app.db import DataStore
from app.mediaserver.emby import MediaServerClient
from app.organizer.templates import build_template_previews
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
) -> tuple[int, dict[str, Any]]:
    if method == "GET" and path == "/api/settings":
        st = store.get_settings()
        return 200, {
            "settings": sanitize_settings_for_client(st),
            "previews": build_template_previews(st),
        }

    if method == "PUT" and path == "/api/settings":
        updated = store.update_settings(body)
        return 200, {
            "settings": sanitize_settings_for_client(updated),
            "previews": build_template_previews(updated),
        }

    if method == "POST" and path == "/api/settings/preview-templates":
        merged = store.get_settings()
        merged.update(body)
        return 200, {"previews": build_template_previews(merged)}

    if method == "POST" and path == "/api/settings/test-qb":
        return 200, tasks.test_qb()

    if method == "POST" and path == "/api/settings/test-tmdb":
        return 200, discover.tmdb.test_connection()

    if method == "POST" and path == "/api/settings/test-bgm":
        return 200, discover.bgm.test_connection()

    if method == "POST" and path == "/api/settings/test-media-server":
        ms = media_server or MediaServerClient(store)
        return 200, ms.test_connection()

    if method == "POST" and path == "/api/settings/test-ntfy":
        st = store.get_settings()
        ok, msg = send_ntfy(st, "测试通知", "CINEMA HUB 通知通道工作正常。")
        return (200 if ok else 400), {"ok": ok, "message": msg}

    if method == "GET" and path == "/api/system/status":
        st = store.get_settings()
        indexers = store.list_indexers()
        enabled_idx = [i for i in indexers if i["enabled"]]
        return 200, {
            "app": APP_NAME,
            "version": APP_VERSION,
            "qb_configured": bool(str(st.get("qb_url") or "").strip()),
            "tmdb_configured": bool(str(st.get("tmdb_api_key") or "").strip()),
            "proxy_enabled": bool(st.get("proxy_enabled") and str(st.get("proxy_url") or "").strip()),
            "ntfy_enabled": bool(st.get("ntfy_enabled") and str(st.get("ntfy_url") or "").strip()),
            "indexers_total": len(indexers),
            "indexers_enabled": len(enabled_idx),
        }

    return 404, {"error": "接口不存在"}
