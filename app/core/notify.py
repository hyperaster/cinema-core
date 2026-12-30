# -*- coding: utf-8 -*-
"""Concise NTFY notification helper with automatic ntfy_host -> ntfy_base fallback."""
from __future__ import annotations

import base64
import re
import urllib.parse
from typing import Any

from app.core.http_client import http_request

_CONTROL_CHARS_RE = re.compile(r"[\r\n\x00]")


def _sanitize_control_chars(value: Any) -> str:
    return _CONTROL_CHARS_RE.sub("", str(value or ""))


def _normalize_base(url: str) -> str:
    u = str(url or "").strip().rstrip("/")
    if not u:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in u):
        return ""
    if "://" not in u:
        u = "https://" + u
    try:
        parts = urllib.parse.urlsplit(u)
        _ = parts.port
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc or not parts.hostname:
        return ""
    return u


def _redirect_validator(base: str):
    origin = urllib.parse.urlsplit(base)
    origin_scheme = origin.scheme.lower()
    origin_host = (origin.hostname or "").lower().rstrip(".")
    origin_port = origin.port or (443 if origin_scheme == "https" else 80)

    def validate(target: str) -> None:
        if _CONTROL_CHARS_RE.search(str(target or "")):
            raise ValueError("NTFY 重定向目标包含控制字符")
        try:
            target_parts = urllib.parse.urlsplit(target)
            target_port = target_parts.port
        except ValueError as exc:
            raise ValueError("NTFY 重定向目标地址无效") from exc
        target_scheme = target_parts.scheme.lower()
        target_host = (target_parts.hostname or "").lower().rstrip(".")
        if (
            target_scheme not in ("http", "https")
            or not target_host
            or target_parts.username is not None
            or target_parts.password is not None
        ):
            raise ValueError("禁止 NTFY 重定向到不安全的地址")
        if target_host != origin_host:
            raise ValueError("禁止 NTFY 重定向到第三方主机")
        if target_scheme == origin_scheme:
            if target_port is None:
                target_port = 443 if target_scheme == "https" else 80
            if target_port != origin_port:
                raise ValueError("禁止 NTFY 重定向到不同端口")
            return
        if origin_scheme == "http" and target_scheme == "https":
            if target_port is None:
                target_port = 443
            if target_port == origin_port or (origin_port == 80 and target_port == 443):
                return
        raise ValueError("禁止 NTFY 重定向到不安全的地址")

    return validate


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
    topic = _sanitize_control_chars(settings.get("ntfy_topic")).strip().strip("/")
    if not endpoints or not topic:
        return False, "NTFY 服务地址或推送话题未配置"

    # Use RFC2047 UTF-8 header encoding for non-ASCII titles
    safe_title = _sanitize_control_chars(title).strip()
    b64_title = base64.b64encode(f"[CINEMA HUB] {safe_title}".encode("utf-8")).decode("ascii")
    headers: dict[str, str] = {
        "Title": f"=?UTF-8?B?{b64_title}?=",
        "Priority": _sanitize_control_chars(priority).strip() or "default",
        "Content-Type": "text/plain; charset=utf-8",
    }
    safe_tags = _sanitize_control_chars(tags).strip()
    if safe_tags:
        headers["Tags"] = safe_tags
    token = _sanitize_control_chars(settings.get("ntfy_token")).strip()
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
                validate_redirect=_redirect_validator(base),
            )
            if idx > 0:
                return True, f"内网直连失败，已自动回退公网发送成功 ({base}/{topic})"
            return True, f"通知发送成功 ({base}/{topic})"
        except Exception as e:
            errors.append(f"{base}: {e}")

    return False, "通知发送失败 — " + " | ".join(errors)
