# -*- coding: utf-8 -*-
"""Public BitTorrent tracker utilities: built-in curated list, remote best-list fetch, magnet enrichment."""
from __future__ import annotations

import threading
import time
import urllib.parse
from typing import Iterable

from app.core.http_client import http_request

DEFAULT_PUBLIC_TRACKERS: tuple[str, ...] = (
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://open.tracker.cl:1337/announce",
    "udp://tracker.qu.ax:6969/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.tiny-vps.com:6969/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://explodie.org:6969/announce",
    "udp://tracker.bittor.pw:1337/announce",
    "udp://tracker.moeking.me:6969/announce",
    "udp://tracker1.bt.moestack.com:80/announce",
    "https://tracker.tamersunion.org:443/announce",
    "https://tracker.gbitt.info:443/announce",
    "http://tracker.bt4g.com:2095/announce",
    "http://tracker.mywaifu.best:6969/announce",
    "http://tracker.opentrackr.org:1337/announce",
)

_REMOTE_BEST_URL = "https://raw.githubusercontent.com/ngosang/trackerslist/master/trackers_best.txt"
_REMOTE_TTL_SEC = 24 * 3600
_REMOTE_RETRY_SEC = 600
_REMOTE_TIMEOUT_SEC = 5
_MAX_TRACKERS = 24

# NOTE: avoid non-ASCII in static constants; keep file charset UTF-8.

_CACHE_LOCK = threading.Lock()
_CACHED_TRACKERS: list[str] | None = None
_CACHED_AT: float = 0.0
_NEXT_FETCH_AT: float = 0.0


def _dedup_key(tracker: str) -> str:
    """Normalize tracker URLs to host[:port] so UDP/HTTP variants of the same tracker dedupe."""
    raw = tracker.strip().rstrip("/")
    if not raw:
        return ""
    try:
        parts = urllib.parse.urlsplit(raw)
        host = (parts.hostname or "").lower()
        if host:
            port = parts.port
            return f"{host}:{port}" if port else host
    except ValueError:
        pass
    return raw.lower()


def _merge_trackers(remote: Iterable[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for raw in list(remote) + list(DEFAULT_PUBLIC_TRACKERS):
        t = str(raw or "").strip()
        if not t or not t.lower().startswith(("udp://", "http://", "https://")):
            continue
        key = _dedup_key(t)
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(t)
        if len(merged) >= _MAX_TRACKERS:
            break
    return merged


def _fetch_remote_best(proxy_url: str = "") -> list[str]:
    try:
        resp = http_request(_REMOTE_BEST_URL, proxy_url=proxy_url, timeout=_REMOTE_TIMEOUT_SEC)
        text = resp.text("utf-8")
        out: list[str] = []
        for line in text.splitlines():
            s = line.strip()
            if s and s.lower().startswith(("udp://", "http://", "https://")):
                out.append(s)
        return out
    except Exception:
        return []


def get_public_trackers(proxy_url: str = "", *, fetch_remote: bool = False) -> list[str]:
    """Return a deduplicated list (max 24) of public trackers.

    The remote ngosang/trackerslist best list is only fetched when ``fetch_remote=True`` so
    interactive search never blocks on slow external GitHub connectivity. Failures silently
    fall back to ``DEFAULT_PUBLIC_TRACKERS``; results are cached for 24h.
    """
    global _CACHED_TRACKERS, _CACHED_AT, _NEXT_FETCH_AT

    if not fetch_remote:
        with _CACHE_LOCK:
            if _CACHED_TRACKERS is not None and (time.monotonic() - _CACHED_AT) < _REMOTE_TTL_SEC:
                return list(_CACHED_TRACKERS)
        return _merge_trackers([])

    # Best-effort non-blocking lock acquisition so concurrent callers never pile up on slow remote I/O.
    acquired = _CACHE_LOCK.acquire(timeout=0.25)
    if not acquired:
        with _CACHE_LOCK:
            cached = list(_CACHED_TRACKERS) if _CACHED_TRACKERS is not None else None
        return cached if cached is not None else _merge_trackers([])

    try:
        now = time.monotonic()
        if _CACHED_TRACKERS is not None and (now - _CACHED_AT) < _REMOTE_TTL_SEC:
            return list(_CACHED_TRACKERS)
        if now < _NEXT_FETCH_AT:
            return list(_CACHED_TRACKERS) if _CACHED_TRACKERS is not None else _merge_trackers([])

        remote = _fetch_remote_best(proxy_url)
        if remote:
            _CACHED_TRACKERS = _merge_trackers(remote)
            _CACHED_AT = time.monotonic()
            _NEXT_FETCH_AT = 0.0
            return list(_CACHED_TRACKERS)

        # Remote failed: remember failure briefly and fall back to built-in curated defaults.
        _NEXT_FETCH_AT = time.monotonic() + _REMOTE_RETRY_SEC
        return _merge_trackers([])
    finally:
        try:
            _CACHE_LOCK.release()
        except RuntimeError:
            pass


def enrich_magnet_with_trackers(
    magnet: str,
    *,
    display_name: str = "",
    trackers: list[str] | None = None,
) -> str:
    """Append missing public trackers (and optional display name) to a magnet URI.

    Existing ``tr``/``dn`` params are preserved and deduplicated case-insensitively. Non-magnet
    inputs are returned unchanged.
    """
    if not magnet or not magnet.lower().startswith("magnet:"):
        return magnet

    _base, has_q, query = magnet.partition("?")
    segments = query.split("&") if query else []
    existing_tr: set[str] = set()
    has_dn = False
    for seg in segments:
        if not seg:
            continue
        key, _eq, val = seg.partition("=")
        key_low = key.lower()
        if key_low == "tr":
            decoded = urllib.parse.unquote(val).strip()
            if decoded:
                existing_tr.add(_dedup_key(decoded))
        elif key_low == "dn":
            has_dn = True

    additions: list[str] = []
    if display_name and not has_dn:
        additions.append("dn=" + urllib.parse.quote(str(display_name).strip(), safe=""))

    seen = set(existing_tr)
    target_trackers = trackers if trackers else list(DEFAULT_PUBLIC_TRACKERS)
    for raw_tracker in target_trackers:
        t = str(raw_tracker or "").strip()
        if not t:
            continue
        key = _dedup_key(t)
        if not key or key in seen:
            continue
        seen.add(key)
        additions.append("tr=" + urllib.parse.quote(t, safe=""))

    if not additions:
        return magnet

    if not has_q:
        sep = "?"
    elif magnet.endswith(("?", "&")):
        sep = ""
    else:
        sep = "&"
    return magnet + sep + "&".join(additions)
