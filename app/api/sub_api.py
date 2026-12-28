# -*- coding: utf-8 -*-
"""Subscription CRUD, stalled filtering, and polling trigger API."""
from __future__ import annotations

from typing import Any

from app.db import DataStore
from app.services.sub_service import SubscriptionService


def handle_subscriptions(
    method: str,
    path: str,
    query: dict[str, str],
    body: dict[str, Any],
    store: DataStore,
    subs: SubscriptionService,
) -> tuple[int, dict[str, Any]]:
    st = store.get_settings()
    stalled_days = int(st.get("stalled_days") or 14)

    if method == "GET" and path == "/api/subscriptions":
        items = store.list_subscriptions(
            media_type=(query.get("media_type") or "").strip().lower(),
            status_filter=(query.get("status") or "").strip().lower(),
            anime_kind=(query.get("anime_kind") or "").strip().lower(),
            stalled_days=stalled_days,
        )
        if query.get("include_library") == "1":
            subs.attach_library_status(items, force=False)
        return 200, {"items": items, "stalled_days": stalled_days}

    if method == "POST" and path == "/api/subscriptions":
        created = subs.create_with_enrichment(body)
        return 200, {"item": created}

    if method == "POST" and path == "/api/subscriptions/sync-library":
        mt = str(body.get("media_type") or "").strip().lower()
        res = subs.sync_library_progress(media_type=mt)
        return 200, res

    if method == "POST" and path == "/api/subscriptions/check-all":
        mt = str(body.get("media_type") or "").strip().lower()
        res = subs.poll_all_active(media_type=mt, force=True)
        return 200, res

    parts = [p for p in path.split("/") if p]
    if len(parts) >= 3 and parts[:2] == ["api", "subscriptions"] and parts[2].isdigit():
        sid = int(parts[2])
        if len(parts) == 3 and method == "PUT":
            if not store.get_subscription(sid):
                return 404, {"error": "订阅记录不存在"}
            updated = store.update_subscription(sid, body)
            return 200, {"item": updated}
        if len(parts) == 3 and method == "DELETE":
            ok = store.delete_subscription(sid)
            if not ok:
                return 404, {"error": "订阅记录不存在"}
            return 200, {"ok": True}

    return 404, {"error": "接口不存在"}
