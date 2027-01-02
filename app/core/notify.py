# -*- coding: utf-8 -*-
"""Unified notification helper supporting NTFY (ntfy_host -> ntfy_base fallback) and stdlib SMTP email."""
from __future__ import annotations

import base64
import html
import os
import re
import smtplib
import ssl
import time
import urllib.parse
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any

from app.core.http_client import http_request

_CONTROL_CHARS_RE = re.compile(r"[\r\n\x00]")
_EMAIL_ADDR_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
_DEFAULT_SUBJECT_PREFIX = "[CINEMA HUB]"
_SMTP_TIMEOUT_SEC = 10


def _has_control_chars(value: Any) -> bool:
    return bool(_CONTROL_CHARS_RE.search(str(value or "")))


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
    """Return deduplicated NTFY endpoints in priority order: ntfy_host -> ntfy_base."""
    candidates = [
        _normalize_base(str(settings.get("ntfy_host") or "")),
        _normalize_base(str(settings.get("ntfy_base") or "")),
    ]
    out: list[str] = []
    for ep in candidates:
        if ep and ep not in out:
            out.append(ep)
    return out


def _validate_email_address(addr: str) -> str:
    if _has_control_chars(addr):
        raise ValueError("邮箱地址包含非法控制字符")
    clean = str(addr or "").strip()
    if not clean or not _EMAIL_ADDR_RE.fullmatch(clean):
        raise ValueError(f"邮箱地址格式无效: {clean or '(空)'}")
    return clean


def _parse_mail_recipients(raw_to: str) -> list[str]:
    if _has_control_chars(raw_to):
        raise ValueError("收件人邮箱包含非法控制字符")
    parts = [p.strip() for p in str(raw_to or "").split(",") if p.strip()]
    if not parts:
        raise ValueError("请先填写通知接收邮箱 (mail_to)")
    return [_validate_email_address(p) for p in parts]


def _resolve_mail_security(settings: dict[str, Any], relay_from_env: bool) -> str:
    raw_sec = str(settings.get("mail_security") or "").strip().lower()
    env_sec = os.environ.get("MAIL_SECURITY", "").strip().lower()
    if not raw_sec or (raw_sec == "none" and relay_from_env and env_sec):
        raw_sec = env_sec or "none"
    return raw_sec if raw_sec in ("none", "starttls", "ssl") else "none"


def _parse_relay_host(raw_relay: str, security: str) -> tuple[str, int]:
    if _has_control_chars(raw_relay):
        raise ValueError("SMTP 中继地址包含非法控制字符")
    text = str(raw_relay or "").strip()
    if not text:
        raise ValueError("SMTP 中继地址未配置（请填写 mail_relay_host 或设置环境变量 MAIL_RELAY_HOST）")
    default_port = 465 if security == "ssl" else 587
    if text.startswith("["):
        end = text.find("]")
        if end == -1:
            raise ValueError("SMTP 中继地址格式无效")
        host = text[1:end].strip()
        rest = text[end + 1 :].strip()
        if not rest:
            port = default_port
        elif rest.startswith(":"):
            try:
                port = int(rest[1:])
            except ValueError as exc:
                raise ValueError("SMTP 中继端口无效") from exc
        else:
            raise ValueError("SMTP 中继地址格式无效")
    elif ":" in text:
        host_part, port_part = text.rsplit(":", 1)
        host = host_part.strip()
        try:
            port = int(port_part.strip())
        except ValueError as exc:
            raise ValueError("SMTP 中继端口无效") from exc
    else:
        host = text
        port = default_port

    if not host or any(ch.isspace() for ch in host):
        raise ValueError("SMTP 中继主机名无效")
    if port < 1 or port > 65535:
        raise ValueError("SMTP 中继端口超出范围 (1-65535)")
    return host, port


def _build_email_html(subject: str, message: str, click: str = "") -> str:
    safe_subject = html.escape(subject)
    safe_message = "<br>".join(html.escape(line) for line in str(message or "").splitlines()) or "&nbsp;"
    action_html = ""
    if click:
        safe_url = html.escape(click, quote=True)
        action_html = (
            f'<div style="margin-top:18px;padding-top:14px;border-top:1px solid #262c36;">'
            f'<a href="{safe_url}" style="display:inline-block;padding:8px 14px;'
            f'background:#eab308;color:#0b0d10;font-weight:700;font-size:12px;'
            f'letter-spacing:0.06em;text-decoration:none;border-radius:2px;">OPEN CINEMA HUB</a>'
            f"</div>"
        )
    return (
        '<!doctype html><html><body style="margin:0;padding:24px;background:#0b0d10;'
        'font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,sans-serif;color:#e5e7eb;">'
        '<div style="max-width:560px;margin:0 auto;background:#131720;border:1px solid #262c36;'
        'border-top:3px solid #eab308;border-radius:4px;padding:22px 24px;">'
        '<div style="font-size:11px;letter-spacing:0.14em;color:#eab308;font-weight:700;'
        'text-transform:uppercase;margin-bottom:8px;">CINEMA HUB // NOTIFICATION</div>'
        f'<div style="font-size:17px;font-weight:700;color:#f9fafb;margin-bottom:14px;line-height:1.4;">{safe_subject}</div>'
        f'<div style="font-size:14px;line-height:1.7;color:#cbd5e1;word-break:break-word;">{safe_message}</div>'
        f"{action_html}"
        "</div></body></html>"
    )


def send_email(
    settings: dict[str, Any],
    title: str,
    body: str,
    *,
    click: str = "",
) -> tuple[bool, str]:
    """Send dual-format (text/plain + text/html) email notification via stdlib smtplib and EmailMessage."""
    try:
        recipients = _parse_mail_recipients(str(settings.get("mail_to") or ""))
        cfg_relay = str(settings.get("mail_relay_host") or "").strip()
        env_relay = os.environ.get("MAIL_RELAY_HOST", "").strip()
        raw_relay = cfg_relay or env_relay
        security = _resolve_mail_security(settings, relay_from_env=not bool(cfg_relay))
        host, port = _parse_relay_host(raw_relay, security)

        raw_from_cfg = str(settings.get("mail_from") or "")
        if _has_control_chars(raw_from_cfg):
            raise ValueError("发件人邮箱包含非法控制字符")
        raw_from_env = os.environ.get("MAIL_FROM", "")
        if _has_control_chars(raw_from_env):
            raise ValueError("环境变量 MAIL_FROM 包含非法控制字符")
        raw_from = raw_from_cfg.strip() or raw_from_env.strip()
        mail_from = _validate_email_address(raw_from) if raw_from else recipients[0]

        raw_username = str(settings.get("mail_username") or "")
        if _has_control_chars(raw_username):
            raise ValueError("SMTP 用户名包含非法控制字符")
        username = raw_username.strip()
        password = str(settings.get("mail_password") or "")
        if _has_control_chars(password):
            raise ValueError("SMTP 密码包含非法控制字符")

        raw_prefix = str(settings.get("mail_subject_prefix") or "")
        if _has_control_chars(raw_prefix):
            raise ValueError("邮件主题前缀包含非法控制字符")
        prefix = raw_prefix.strip() or _DEFAULT_SUBJECT_PREFIX

        raw_title = str(title or "")
        if _has_control_chars(raw_title):
            raise ValueError("邮件标题包含非法控制字符")
        clean_title = raw_title.strip() or "通知"
        subject = clean_title if clean_title.startswith("[") else f"{prefix} {clean_title}"

        clean_click = _sanitize_control_chars(click).strip()
        body_str = str(body or "").replace("\x00", "")
        plain_text = f"{body_str}\n\n{clean_click}".strip() if clean_click else body_str

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = formataddr(("CINEMA HUB", mail_from))
        msg["To"] = ", ".join(recipients)
        msg.set_content(plain_text, subtype="plain", charset="utf-8")
        msg.add_alternative(_build_email_html(subject, body_str, click=clean_click), subtype="html", charset="utf-8")
    except ValueError as exc:
        return False, str(exc)

    t0 = time.monotonic()
    try:
        if security == "ssl":
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, timeout=_SMTP_TIMEOUT_SEC, context=ctx) as server:
                server.ehlo()
                if username and password:
                    server.login(username, password)
                server.send_message(msg, from_addr=mail_from, to_addrs=recipients)
        else:
            with smtplib.SMTP(host, port, timeout=_SMTP_TIMEOUT_SEC) as server:
                server.ehlo()
                if security == "starttls":
                    ctx = ssl.create_default_context()
                    server.starttls(context=ctx)
                    server.ehlo()
                if username and password:
                    server.login(username, password)
                server.send_message(msg, from_addr=mail_from, to_addrs=recipients)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return True, f"邮件已发送至 {', '.join(recipients)} ({elapsed_ms}ms)"
    except smtplib.SMTPAuthenticationError as exc:
        return False, f"SMTP 认证失败，请检查账号或授权码：{exc}"
    except smtplib.SMTPResponseException as exc:
        err_text = exc.smtp_error.decode("utf-8", errors="ignore") if isinstance(exc.smtp_error, bytes) else str(exc.smtp_error or "")
        if exc.smtp_code == 501 or "501" in err_text:
            return False, "邮件发送失败 (SMTP 501)：发件人地址与邮箱授权账号不一致，请检查「发件人邮箱 (MAIL_FROM)」是否与 QQ 邮箱授权账号一致"
        return False, f"邮件发送失败 (SMTP {exc.smtp_code})：{err_text.strip() or '中继服务器拒绝请求'}"
    except Exception as exc:
        return False, f"邮件发送失败：{exc}"


def _deliver_ntfy(
    settings: dict[str, Any],
    title: str,
    body: str,
    *,
    priority: str = "default",
    tags: str = "",
) -> tuple[bool, str]:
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


def send_notification(
    settings: dict[str, Any],
    title: str,
    body: str,
    *,
    priority: str = "default",
    tags: str = "",
    force: bool = False,
    click: str = "",
) -> tuple[bool, str]:
    """Route notification by notify_channel ('ntfy' or 'email')."""
    if not force and not settings.get("ntfy_enabled"):
        return False, "通知推送未启用"
    channel = str(settings.get("notify_channel") or "ntfy").strip().lower()
    if channel == "email":
        return send_email(settings, title, body, click=click)
    return _deliver_ntfy(settings, title, body, priority=priority, tags=tags)


def send_ntfy(
    settings: dict[str, Any],
    title: str,
    body: str,
    *,
    priority: str = "default",
    tags: str = "",
    force: bool = False,
    click: str = "",
) -> tuple[bool, str]:
    """Backward-compatible entrypoint that auto-routes via notify_channel."""
    return send_notification(
        settings,
        title,
        body,
        priority=priority,
        tags=tags,
        force=force,
        click=click,
    )
