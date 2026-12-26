# -*- coding: utf-8 -*-
"""Concise NTFY notification helper with automatic ntfy_host -> ntfy_base fallback."""
from __future__ import annotations

import base64
from typing import Any

from app.core.http_client import http_request


def _normalize_base(url: str) -> str:
    u = str(url or "").strip().rstrip("/")
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    return u


def resolve_ntfy_endpoints(settings: dict[str, Any]) -> list[str]:
    """Return deduplicated NTFY endpoints in priority order: ntfy_host -> ntfy_base -> legacy ntfy_url."""
    candidates = [
        _normalize_base(str(settings.get("ntfy_host") or "")),
        _normalize_base(str(settings.get("ntfy_base") or "")),
        _normalize_base(str(settings.get("ntfy_url") or "")),
    ]
    out: list[str] = []
    for ep in candidates:
        if ep and ep not in out:
            out.append(ep)
    return out


def send_ntfy(
    settings: dict[str, Any],
    title: str,
    body: str,
    *,
    priority: str = "default",
    tags: str = "",
    force: bool = False,
) -> tuple[bool, str]:
    if not force and not settings.get("ntfy_enabled"):
        return False, "NTFY 通知未启用"
    endpoints = resolve_ntfy_endpoints(settings)
    topic = str(settings.get("ntfy_topic") or "").strip().strip("/")
    if not endpoints or not topic:
        return False, "NTFY 服务地址或推送话题未配置"

    # Use RFC2047 UTF-8 header encoding for non-ASCII titles
    b64_title = base64.b64encode(f"[CINEMA HUB] {title}".encode("utf-8")).decode("ascii")
    headers: dict[str, str] = {
        "Title": f"=?UTF-8?B?{b64_title}?=",
        "Priority": priority,
        "Content-Type": "text/plain; charset=utf-8",
    }
    if tags:
        headers["Tags"] = tags
    token = str(settings.get("ntfy_token") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    errors: list[str] = []
    for idx, base in enumerate(endpoints):
        try:
            http_request(
                f"{base}/{topic}",
                method="POST",
                headers=headers,
                data=body.encode("utf-8"),
                timeout=10,
            )
            if idx > 0:
                return True, f"内网直连失败，已自动回退公网发送成功 ({base}/{topic})"
            return True, f"通知发送成功 ({base}/{topic})"
        except Exception as e:
            errors.append(f"{base}: {e}")

    return False, "通知发送失败 — " + " | ".join(errors)
