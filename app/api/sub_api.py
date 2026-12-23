# -*- coding: utf-8 -*-
"""Subscription CRUD, stalled filtering, polling trigger, and Ani-RSS import API."""
from __future__ import annotations

from typing import Any

from app.db import DataStore
from app.services.import_service import import_anirss_entries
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

    if method == "POST" and path == "/api/subscriptions/import-anirss":
        raw_items = body.get("items")
        res = import_anirss_entries(store, raw_items)
        return 200, res

    parts = [p for p in path.split("/") if p]
    if len(parts) >= 3 and parts[:2] == ["api", "subscriptions"] and parts[2].isdigit():
        sid = int(parts[2])
        if len(parts) == 3 and method == "PUT":
            updated = store.update_subscription(sid, body)
            return 200, {"item": updated}
        if len(parts) == 3 and method == "DELETE":
            ok = store.delete_subscription(sid)
            if not ok:
                return 404, {"error": "订阅记录不存在"}
            return 200, {"ok": True}
        if len(parts) == 4 and parts[3] == "check" and method == "POST":
            res = subs.check_subscription(sid)
            return 200, res

    return 404, {"error": "接口不存在"}
