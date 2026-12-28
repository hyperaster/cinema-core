# -*- coding: utf-8 -*-
"""Live BEP-15 UDP tracker scrape for real-time seeder/leecher verification (pure stdlib)."""
from __future__ import annotations

import random
import re
import socket
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, as_completed

SCRAPE_UDP_TRACKERS: list[tuple[str, int]] = [
    ("tracker.opentrackr.org", 1337),
    ("tracker.torrent.eu.org", 451),
    ("open.demonii.com", 1337),
]

_PROTOCOL_ID = 0x41727101980
_ACTION_CONNECT = 0
_ACTION_SCRAPE = 2
_MAX_HASHES = 64
_TOTAL_BUDGET_SEC = 2.0
_CACHE_TTL_SEC = 120.0
_CACHE_MAX_ENTRIES = 2000
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")

_CACHE_LOCK = threading.Lock()
# hash -> (max_seeders, max_leechers, fetched_at_monotonic)
_CACHE: dict[str, tuple[int, int, float]] = {}


def _prune_cache_locked(now: float) -> None:
    expired = [k for k, v in _CACHE.items() if (now - v[2]) >= _CACHE_TTL_SEC]
    for k in expired:
        _CACHE.pop(k, None)
    if len(_CACHE) > _CACHE_MAX_ENTRIES:
        excess = len(_CACHE) - _CACHE_MAX_ENTRIES
        oldest = sorted(_CACHE.items(), key=lambda kv: kv[1][2])[:excess]
        for k, _v in oldest:
            _CACHE.pop(k, None)


def _udp_exchange(host: str, port: int, payload: bytes, timeout: float) -> bytes | None:
    """Send one UDP datagram and read one reply. Never raises; returns None on any error."""
    try:
        infos = socket.getaddrinfo(host, int(port), type=socket.SOCK_DGRAM)
    except Exception:
        return None
    if not infos:
        return None
    wait = max(0.05, float(timeout))
    for info in infos[:4]:
        try:
            family, socktype, proto = int(info[0]), int(info[1]), int(info[2])
            sockaddr = info[4]
        except Exception:
            continue
        sock = None
        try:
            sock = socket.socket(family, socktype, proto)
            sock.settimeout(wait)
            sock.connect(sockaddr)
            sock.send(payload)
            data = sock.recv(4096)
            if data:
                return data
        except Exception:
            continue
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
    return None


def _scrape_tracker(
    host: str,
    port: int,
    hashes: list[str],
    *,
    timeout: float,
    deadline: float,
) -> dict[str, tuple[int, int]] | None:
    """Perform BEP-15 connect + scrape on one UDP tracker. Returns hash -> (seeders, leechers) or None."""
    if not hashes:
        return None
    try:
        conn_tx = random.randint(0, 0xFFFFFFFF)
        connect_payload = struct.pack(">QII", _PROTOCOL_ID, _ACTION_CONNECT, conn_tx)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        data = _udp_exchange(host, port, connect_payload, min(timeout, remaining))
        if not data or len(data) < 16:
            return None
        action, rx_tx = struct.unpack(">II", data[:8])
        if action != _ACTION_CONNECT or rx_tx != conn_tx:
            return None
        connection_id = struct.unpack(">Q", data[8:16])[0]

        scrape_tx = random.randint(0, 0xFFFFFFFF)
        hash_bytes = [bytes.fromhex(h) for h in hashes]
        scrape_payload = struct.pack(">QII", connection_id, _ACTION_SCRAPE, scrape_tx) + b"".join(hash_bytes)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        data = _udp_exchange(host, port, scrape_payload, min(timeout, remaining))
        if not data or len(data) < 8:
            return None
        action, rx_tx = struct.unpack(">II", data[:8])
        if action != _ACTION_SCRAPE or rx_tx != scrape_tx:
            return None
        body = data[8:]
        count = min(len(hashes), len(body) // 12)
        out: dict[str, tuple[int, int]] = {}
        for i in range(count):
            seeders, _completed, leechers = struct.unpack(">III", body[i * 12 : (i + 1) * 12])
            out[hashes[i]] = (max(0, int(seeders)), max(0, int(leechers)))
        return out
    except Exception:
        return None


def scrape_live_peers(
    hex_hashes: list[str],
    *,
    timeout: float = 1.5,
) -> tuple[dict[str, tuple[int, int]], int]:
    """Query public UDP trackers in parallel for real-time seeders/leechers.

    Returns ``(results_map, responded_tracker_count)`` where ``results_map[hash] = (max_seeders,
    max_leechers)``. Uses a 120s in-memory TTL cache per info_hash (max 2000 entries) so repeated
    searches/refreshes stay instant. Never raises.
    """
    normalized: list[str] = []
    seen: set[str] = set()
    try:
        for raw in hex_hashes or []:
            h = str(raw or "").strip().lower()
            if not _HEX40_RE.match(h) or h in seen:
                continue
            seen.add(h)
            normalized.append(h)
            if len(normalized) >= _MAX_HASHES:
                break
    except Exception:
        return {}, 0
    if not normalized:
        return {}, 0

    now = time.monotonic()
    results: dict[str, tuple[int, int]] = {}
    to_query: list[str] = []
    cache_hits = 0
    with _CACHE_LOCK:
        _prune_cache_locked(now)
        for h in normalized:
            entry = _CACHE.get(h)
            if entry is not None and (now - entry[2]) < _CACHE_TTL_SEC:
                results[h] = (entry[0], entry[1])
                cache_hits += 1
            else:
                to_query.append(h)

    responded = 0
    new_values: dict[str, tuple[int, int]] = {}
    if to_query:
        deadline = time.monotonic() + _TOTAL_BUDGET_SEC
        pool = ThreadPoolExecutor(max_workers=min(3, max(1, len(SCRAPE_UDP_TRACKERS))))
        futs = []
        try:
            for host, port in SCRAPE_UDP_TRACKERS:
                futs.append(
                    pool.submit(
                        _scrape_tracker,
                        host,
                        port,
                        to_query,
                        timeout=timeout,
                        deadline=deadline,
                    )
                )
            wait_budget = max(0.05, deadline - time.monotonic()) + 0.05
            for fut in as_completed(futs, timeout=wait_budget):
                try:
                    res = fut.result()
                except Exception:
                    res = None
                if res is None:
                    continue
                responded += 1
                for h, pair in res.items():
                    prev = new_values.get(h)
                    if prev is None:
                        new_values[h] = pair
                    else:
                        new_values[h] = (max(prev[0], pair[0]), max(prev[1], pair[1]))
        except FuturesTimeoutError:
            pass
        except Exception:
            pass
        finally:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass

    if new_values:
        fetched_at = time.monotonic()
        with _CACHE_LOCK:
            for h, pair in new_values.items():
                _CACHE[h] = (pair[0], pair[1], fetched_at)
            _prune_cache_locked(fetched_at)
        for h, pair in new_values.items():
            results[h] = pair

    effective_responded = responded
    if effective_responded == 0 and cache_hits > 0:
        effective_responded = 1
    return results, effective_responded
