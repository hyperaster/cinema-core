# -*- coding: utf-8 -*-
"""Concise NTFY notification helper following Endfield notification standards."""
from __future__ import annotations

import base64
from typing import Any

from app.core.http_client import http_request


def send_ntfy(
    settings: dict[str, Any],
    title: str,
    body: str,
    *,
    priority: str = "default",
    tags: str = "",
) -> tuple[bool, str]:
    if not settings.get("ntfy_enabled"):
        return False, "NTFY 通知未启用"
    base = str(settings.get("ntfy_url") or "").rstrip("/")
    topic = str(settings.get("ntfy_topic") or "").strip().lstrip("/")
    if not base or not topic:
        return False, "NTFY 地址或话题未配置"

    headers: dict[str, str] = {
        "Title": f"[CINEMA HUB] {title}".encode("utf-8").decode("latin-1", errors="ignore"),
        "Priority": priority,
        "Content-Type": "text/plain; charset=utf-8",
    }
    # Use RFC2047 UTF-8 header encoding for non-ASCII titles
    b64_title = base64.b64encode(f"[CINEMA HUB] {title}".encode("utf-8")).decode("ascii")
    headers["Title"] = f"=?UTF-8?B?{b64_title}?="
    if tags:
        headers["Tags"] = tags
    token = str(settings.get("ntfy_token") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        http_request(
            f"{base}/{topic}",
            method="POST",
            headers=headers,
            data=body.encode("utf-8"),
            timeout=12,
        )
        return True, "通知发送成功"
    except Exception as e:
        return False, str(e)
