# -*- coding: utf-8 -*-
"""Task service: Ani-RSS metadata-bound download creation, qBittorrent polling, and unified organizing."""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import os
import re
import socket
import threading
import time
import uuid
from typing import Any
from urllib.parse import urlsplit

from app.core.http_client import http_request
from app.core.notify import send_notification
from app.core.trackers import enrich_magnet_with_trackers, get_public_trackers
from app.db import DataStore
from app.downloader.base import BaseDownloader, DownloaderError, map_remote_path_to_local
from app.downloader.factory import create_downloader
from app.organizer.engine import OrganizerEngine
try:
    from app.organizer.engine import IncompleteSourceError
except ImportError:
    class IncompleteSourceError(RuntimeError):
        pass
from app.organizer.templates import sanitize_segment

_MAGNET_HASH_RE = re.compile(r"btih:([A-Fa-f0-9]{40}|[A-Z2-7]{32})", re.I)
_URL_HEX_HASH_RE = re.compile(r"(?i)(?<![0-9a-f])([0-9a-f]{40})(?![0-9a-f])")


def _validate_download_source(link: str, *, proxy_enabled: bool = False) -> None:
    """Allow only magnet links or public http/https URLs so task creation cannot be used for SSRF."""
    if link.lower().startswith("magnet:"):
        return
    try:
        u = urlsplit(link)
        host = (u.hostname or "").lower()
        port = u.port
    except ValueError:
        raise ValueError("下载链接格式无效")
    if u.scheme not in ("http", "https") or not host:
        raise ValueError("下载链接仅支持 http/https 或磁力链接")
    if u.username or u.password:
        raise ValueError("下载链接不可包含认证信息")
    if host in ("localhost",) or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("禁止访问内网或本地地址")
    try:
        # Literal IP check
        addr = ipaddress.ip_address(host.strip("[]"))
        if not addr.is_global:
            raise ValueError("禁止访问内网、回环或保留地址")
    except ValueError as e:
        if "禁止访问" in str(e):
            raise
        if "." not in host:
            raise ValueError("禁止访问内网或本地主机名")
        # When routing via HTTP/SOCKS proxy, remote proxy resolves DNS; local DNS may return
        # Fake-IP (198.18.0.0/15) or poisoned loopback IPs for blocked public domains.
        if proxy_enabled:
            return
        # Direct mode: resolve and reject if any resolved address is non-global
        try:
            infos = socket.getaddrinfo(host, port or (443 if u.scheme == "https" else 80), type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError(f"无法解析下载链接域名：{host}") from exc
        for info in infos:
            try:
                ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
            except ValueError:
                continue
            if not ip.is_global:
                raise ValueError("禁止访问内网、回环或保留地址")


def _extract_magnet_hex_hash(magnet: str) -> str:
    m = _MAGNET_HASH_RE.search(magnet or "")
    if not m:
        return ""
    raw = m.group(1)
    if len(raw) == 40:
        return raw.lower()
    if len(raw) == 32:
        try:
            return base64.b32decode(raw.upper()).hex().lower()
        except Exception:
            return raw.lower()
    return ""


def _extract_url_hex_hash(url: str) -> str:
    m = _URL_HEX_HASH_RE.search(url or "")
    if not m:
        return ""
    return m.group(1).lower()


def _extract_torrent_info_hash(torrent_bytes: bytes) -> str:
    """Parse top-level torrent dict minimally and SHA-1 hash the raw ``info`` value."""
    data = torrent_bytes or b""

    def _skip_i(start: int) -> int:
        if start >= len(data) or data[start : start + 1] != b"i":
            raise ValueError("invalid integer")
        end = data.index(b"e", start + 1)
        int(data[start + 1 : end])
        return end + 1

    def _parse_string(start: int) -> tuple[bytes, int]:
        colon = data.index(b":", start)
        length = int(data[start:colon])
        if length < 0:
            raise ValueError("negative string length")
        s_start = colon + 1
        s_end = s_start + length
        if s_end > len(data):
            raise ValueError("truncated string")
        return data[s_start:s_end], s_end

    def _skip_value(start: int) -> int:
        if start >= len(data):
            raise ValueError("unexpected end")
        ch = data[start : start + 1]
        if ch == b"i":
            return _skip_i(start)
        if ch in (b"l", b"d"):
            pos = start + 1
            if ch == b"d":
                while pos < len(data) and data[pos : pos + 1] != b"e":
                    _, pos = _parse_string(pos)
                    pos = _skip_value(pos)
            else:
                while pos < len(data) and data[pos : pos + 1] != b"e":
                    pos = _skip_value(pos)
            if pos >= len(data):
                raise ValueError("unterminated container")
            return pos + 1
        if ch.isdigit():
            _, pos = _parse_string(start)
            return pos
        raise ValueError("invalid bencode token")

    try:
        if data[:1] != b"d":
            return ""
        pos = 1
        while pos < len(data) and data[pos : pos + 1] != b"e":
            key, pos = _parse_string(pos)
            value_start = pos
            value_end = _skip_value(value_start)
            if key == b"info":
                return hashlib.sha1(data[value_start:value_end]).hexdigest().lower()
            pos = value_end
    except Exception:
        return ""
    return ""


def _fetch_torrent_bytes_with_retry(url: str, proxy_url: str, attempts: int = 3) -> bytes | None:
    total = max(1, int(attempts))
    proxy_enabled = bool(proxy_url)
    validate_redirect = lambda target: _validate_download_source(target, proxy_enabled=proxy_enabled)
    for idx in range(total):
        try:
            resp = http_request(
                url,
                proxy_url=proxy_url,
                timeout=20,
                validate_redirect=validate_redirect,
                max_bytes=20 * 1024 * 1024,
            )
            if resp.body and resp.body.startswith(b"d"):
                return resp.body
        except Exception:
            pass
        if idx < total - 1:
            time.sleep(0.8 * (2 ** idx))
    return None


def _map_local_to_remote_path(local_path: str, local_root: str, remote_root: str) -> str:
    lp = (local_path or "").strip()
    if not lp:
        return ""
    l_root = (local_root or "").rstrip("/")
    r_root = (remote_root or "").rstrip("/")
    if l_root and r_root and l_root != r_root and (lp == l_root or lp.startswith(l_root + "/")):
        return r_root + lp[len(l_root) :]
    return lp


CHANNEL_TAG_MAP: dict[str, str] = {
    "movie": "cmhub-ch-movie",
    "tv": "cmhub-ch-tv",
    "anime": "cmhub-ch-anime",
}

CHANNEL_TAG_SETTING_KEYS: dict[str, str] = {
    "movie": "qb_tag_movie",
    "tv": "qb_tag_tv",
    "anime": "qb_tag_anime",
}

CHANNEL_TAG_ALIASES: dict[str, str] = {
    "cmhub-ch-movie": "movie", "movie": "movie", "movies": "movie", "电影": "movie",
    "cmhub-ch-tv": "tv", "tv": "tv", "series": "tv", "drama": "tv", "剧集": "tv", "电视剧": "tv",
    "cmhub-ch-anime": "anime", "anime": "anime", "animation": "anime", "动画": "anime", "番剧": "anime",
}


def _resolve_channel_tags(st: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for channel, key in CHANNEL_TAG_SETTING_KEYS.items():
        fallback = CHANNEL_TAG_MAP[channel]
        raw = st.get(key) if isinstance(st, dict) else None
        tag = str(raw or "").strip().replace(",", "-").strip()[:48]
        out[channel] = tag or fallback
    return out


resolve_channel_tags = _resolve_channel_tags


def _int_or(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _float_or(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_torrent_tags(raw: Any) -> list[str]:
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        items = raw.split(",")
    else:
        items = []
    return [str(x).strip().lower() for x in items if str(x).strip()]


def _classify_torrent_channel(
    tor: dict[str, Any],
    tasks_by_hash: dict[str, dict[str, Any]],
    tasks_by_tag: dict[str, dict[str, Any]],
    channel_tag_map: dict[str, str] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    tokens = _parse_torrent_tags(tor.get("tags") or tor.get("labels"))

    thash = str(tor.get("hash") or "").strip().lower()
    matched: dict[str, Any] | None = tasks_by_hash.get(thash) if thash else None
    if not matched:
        for tok in tokens:
            if tok.startswith("cmhub-") and tok in tasks_by_tag:
                matched = tasks_by_tag[tok]
                break

    token_channels = dict(CHANNEL_TAG_ALIASES)
    if channel_tag_map:
        for ch, custom_tag in channel_tag_map.items():
            tag = str(custom_tag or "").strip().lower()
            if ch in ("movie", "tv", "anime") and tag:
                token_channels[tag] = ch

    channel = ""
    # 1. Explicit channel tag token matching CHANNEL_TAG_ALIASES
    for tok in tokens:
        if tok in token_channels:
            channel = token_channels[tok]
            break
    # 2. Matched DB task's media_type
    if not channel and matched:
        mt = str(matched.get("media_type") or "").strip().lower()
        if mt in ("movie", "tv", "anime"):
            channel = mt
    # 3. save_path segment fallback (basename or parent directory)
    if not channel:
        sp = str(tor.get("save_path") or tor.get("content_path") or "").strip().rstrip("/\\")
        parts = [p for p in re.split(r"[\\/]+", sp) if p]
        segments: list[str] = []
        if parts:
            segments.append(parts[-1].lower())
            if len(parts) >= 2:
                segments.append(parts[-2].lower())
        for seg in segments:
            for pref, ch in (("movie_", "movie"), ("tv_", "tv"), ("anime_", "anime")):
                if seg.startswith(pref):
                    channel = ch
                    break
            if channel:
                break
    return channel, matched


_DL_STATE_MAP: dict[str, tuple[str, str, bool]] = {
    "metadl": ("获取元数据", "正在拉取磁力元数据；若长期停留在 0%，通常表示该磁力无有效做种节点或已失效，建议更换资源。", True),
    "forcedmetadl": ("获取元数据", "正在拉取磁力元数据；若长期停留在 0%，通常表示该磁力无有效做种节点或已失效，建议更换资源。", True),
    "stalleddl": ("等待做种", "当前无可用做种节点或下载速度为 0，正在等待连接。", True),
    "missingfiles": ("文件缺失", "下载器提示源文件缺失（可能文件已被移库或手动删除）。", True),
    "error": ("下载出错", "下载器报告任务错误，请检查磁盘空间、权限或种子状态。", True),
    "pauseddl": ("已暂停", "任务在下载器中处于暂停状态，恢复后方可继续下载入库。", True),
    "stoppeddl": ("已暂停", "任务在下载器中处于暂停状态，恢复后方可继续下载入库。", True),
    "queueddl": ("排队校验", "任务正在下载器队列中等待或校验文件。", False),
    "allocating": ("排队校验", "任务正在下载器队列中等待或校验文件。", False),
    "checkingdl": ("排队校验", "任务正在下载器队列中等待或校验文件。", False),
    "checkingresumedata": ("排队校验", "任务正在下载器队列中等待或校验文件。", False),
    "downloading": ("下载中", "", False),
    "forceddl": ("下载中", "", False),
    "uploading": ("已完成/做种", "", False),
    "stalledup": ("已完成/做种", "", False),
    "pausedup": ("已完成/做种", "", False),
    "stoppedup": ("已完成/做种", "", False),
    "queuedup": ("已完成/做种", "", False),
    "forcedup": ("已完成/做种", "", False),
    "checkingup": ("已完成/做种", "", False),
    "seeding": ("已完成/做种", "", False),
}

_UNSAFE_TRANSIT_STATES = frozenset({
    "checkingup",
    "checkingdl",
    "checkingresumedata",
    "moving",
    "allocating",
    "metadl",
    "forcedmetadl",
    "downloading",
    "stalleddl",
    "queueddl",
    "pauseddl",
    "stoppeddl",
    "forceddl",
    "error",
    "missingfiles",
})

_STABLE_DONE_STATES = frozenset({
    "uploading",
    "stalledup",
    "pausedup",
    "stoppedup",
    "queuedup",
    "forcedup",
    "seeding",
    "complete",
    "completed",
})


def _describe_dl_state(
    state: str,
    progress_pct: float,
    dlspeed: int,
    num_seeds: int,
) -> tuple[str, str, bool]:
    meta = _DL_STATE_MAP.get(str(state or "").strip().lower())
    if meta:
        return meta
    raw = str(state or "").strip()
    return (raw.upper() if raw else "未知状态", "", False)


class TaskService:
    def __init__(self, store: DataStore, media_server: Any | None = None):
        self.store = store
        self.media_server = media_server
        try:
            self.organizer = OrganizerEngine(store, media_server=media_server)
        except TypeError:
            self.organizer = OrganizerEngine(store)
        self._organize_lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._refresh_timer: threading.Timer | None = None
        self._dl_lock = threading.Lock()
        self._dl_healthy: bool | None = None
        self._dl_error: str = ""
        self._dl_checked_at: int = 0
        self._dl_fail_streak: int = 0
        self._dl_alert_sent: bool = False

    def _qb(self) -> BaseDownloader:
        return create_downloader(self.store.get_settings())

    def _schedule_media_server_refresh(self, delay_sec: float = 6.0) -> None:
        media_server = self.media_server
        if media_server is None:
            return
        try:
            if not media_server.is_configured():
                return
        except Exception:
            return

        def _run() -> None:
            try:
                media_server.trigger_library_refresh()
            except Exception:
                pass

        with self._refresh_lock:
            if self._refresh_timer is not None:
                try:
                    self._refresh_timer.cancel()
                except Exception:
                    pass
            timer = threading.Timer(float(delay_sec), _run)
            timer.daemon = True
            self._refresh_timer = timer
            timer.start()

    def _record_downloader_health(self, ok: bool, error: str = "") -> None:
        now = int(time.time())
        should_alert = False
        err_clean = (error or "").strip()[:240]
        with self._dl_lock:
            self._dl_healthy = ok
            self._dl_checked_at = now
            if ok:
                self._dl_error = ""
                self._dl_fail_streak = 0
                self._dl_alert_sent = False
            else:
                self._dl_error = err_clean or "下载器连接失败"
                self._dl_fail_streak += 1
                if self._dl_fail_streak >= 3 and not self._dl_alert_sent:
                    self._dl_alert_sent = True
                    should_alert = True

        if should_alert:
            try:
                st = self.store.get_settings()
                if st.get("ntfy_enabled"):
                    dl_type = str(st.get("downloader_type") or "qbittorrent").upper()
                    send_notification(
                        st,
                        f"下载器失联告警 ({dl_type})",
                        f"连续 3 次心跳检测失败，请检查下载器服务与网络。\n错误: {err_clean or '连接超时'}",
                    )
            except Exception:
                pass

    def get_downloader_health(self) -> dict[str, Any]:
        st = self.store.get_settings()
        configured = bool(str(st.get("qb_url") or "").strip())
        if not configured:
            return {"configured": False, "healthy": None, "error": "", "checked_at": 0}
        with self._dl_lock:
            return {
                "configured": True,
                "healthy": self._dl_healthy,
                "error": self._dl_error,
                "checked_at": self._dl_checked_at,
            }

    def probe_downloader_health(self, *, min_interval_sec: int = 120) -> dict[str, Any]:
        st = self.store.get_settings()
        if not str(st.get("qb_url") or "").strip():
            with self._dl_lock:
                self._dl_healthy = None
                self._dl_error = ""
                self._dl_fail_streak = 0
                self._dl_alert_sent = False
            return self.get_downloader_health()
        now = int(time.time())
        with self._dl_lock:
            if self._dl_checked_at > 0 and (now - self._dl_checked_at) < min_interval_sec:
                return {
                    "configured": True,
                    "healthy": self._dl_healthy,
                    "error": self._dl_error,
                    "checked_at": self._dl_checked_at,
                }
        try:
            res = self._qb().test()
            ok = bool(res.get("ok"))
            self._record_downloader_health(ok, "" if ok else str(res.get("message") or "连接异常"))
        except Exception as e:
            self._record_downloader_health(False, str(e))
        return self.get_downloader_health()

    def test_qb(self) -> dict[str, Any]:
        try:
            res = self._qb().test()
            ok = bool(res.get("ok"))
            self._record_downloader_health(ok, "" if ok else str(res.get("message") or "连接异常"))
            return res
        except Exception as e:
            self._record_downloader_health(False, str(e))
            raise

    def _push_source_to_downloader(
        self,
        source_link: str,
        *,
        title: str,
        info_hash: str,
        remote_save_path: str,
        category: str,
        combined_tags: str,
        proxy_url: str,
        proxy_enabled: bool,
    ) -> tuple[str, str]:
        info_hash = str(info_hash or "").strip().lower()
        torrent_bytes: bytes | None = None

        if source_link.lower().startswith("magnet:"):
            source_link = enrich_magnet_with_trackers(
                source_link,
                display_name=title,
                trackers=get_public_trackers(proxy_url, fetch_remote=True),
            )
            if not info_hash:
                info_hash = _extract_magnet_hex_hash(source_link)
        else:
            torrent_bytes = _fetch_torrent_bytes_with_retry(source_link, proxy_url, attempts=3)
            if torrent_bytes is not None and not info_hash:
                info_hash = _extract_torrent_info_hash(torrent_bytes)
            if torrent_bytes is None:
                if not info_hash:
                    info_hash = _extract_url_hex_hash(source_link)
                if info_hash:
                    source_link = enrich_magnet_with_trackers(
                        f"magnet:?xt=urn:btih:{info_hash}",
                        display_name=title,
                        trackers=get_public_trackers(proxy_url, fetch_remote=True),
                    )
                elif proxy_enabled:
                    raise RuntimeError("种子文件预抓取失败，且无法提取 info_hash 回退磁力链接，请检查代理或稍后重试")

        qb = self._qb()
        duplicate_adopted = False
        try:
            added_ref = qb.add_torrent(
                urls="" if torrent_bytes else source_link,
                torrent_bytes=torrent_bytes,
                save_path=remote_save_path,
                category=category,
                tags=combined_tags,
            )
        except DownloaderError as e:
            # qBittorrent returns HTTP 409 when the hash already exists (e.g. an earlier
            # attempt added it but the task row was never saved). Adopt it by its known hash.
            if "HTTP 409" in str(e) and info_hash:
                added_ref = info_hash
                duplicate_adopted = True
            else:
                raise
        if duplicate_adopted and info_hash and hasattr(qb, "add_tags"):
            try:
                qb.add_tags(info_hash, combined_tags)  # type: ignore[attr-defined]
            except Exception:
                pass
        if duplicate_adopted and info_hash and hasattr(qb, "add_trackers"):
            try:
                qb.add_trackers(info_hash, get_public_trackers(proxy_url, fetch_remote=False))  # type: ignore[attr-defined]
            except Exception:
                pass
        if not info_hash and added_ref and added_ref.lower() not in ("ok.", "ok"):
            info_hash = added_ref.strip().lower()
        return info_hash, source_link

    def create_download_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        st = self.store.get_settings()
        media_type = str(payload.get("media_type") or "movie").lower()
        if media_type not in ("movie", "tv", "anime"):
            raise ValueError("不支持的媒体类型")
        anime_kind = str(payload.get("anime_kind") or ("tv" if media_type == "anime" else "")).lower()
        title = str(payload.get("title") or "").strip()
        if not title:
            raise ValueError("作品标题不能为空")
        download_url = str(payload.get("download_url") or "").strip()
        magnet_url = str(payload.get("magnet_url") or "").strip()
        if download_url.lower().startswith("magnet:") and not magnet_url:
            magnet_url, download_url = download_url, ""
        if download_url.startswith("//"):
            download_url = "https:" + download_url
        source_link = magnet_url or download_url
        if not source_link:
            raise ValueError("缺少有效的种子或磁力链接")
        if not source_link.lower().startswith(("magnet:", "http://", "https://")):
            raise ValueError("种子下载链接必须以 magnet:、http:// 或 https:// 开头")
        proxy_enabled = bool(st.get("proxy_enabled"))
        proxy_url = str(st.get("proxy_url") or "").strip() if proxy_enabled else ""
        _validate_download_source(source_link, proxy_enabled=proxy_enabled)

        tag = f"cmhub-{uuid.uuid4().hex[:10]}"
        channel_tags = _resolve_channel_tags(st)
        channel_tag = channel_tags[media_type]
        combined_tags = f"{channel_tag},{tag}"
        info_hash = str(payload.get("info_hash") or "").strip().lower()

        # Dedicated subdirectory under /DOWNLOADS so each bound task stays isolated
        qb_remote_root = str(st.get("qb_remote_root") or "/DOWNLOADS").rstrip("/")
        qb_save_root = str(st.get("qb_save_root") or "/DOWNLOADS").rstrip("/")
        safe_dir = sanitize_segment(f"{media_type}_{title}_{tag[-6:]}")[:90]
        remote_save_path = f"{qb_remote_root}/{safe_dir}"
        local_save_path = f"{qb_save_root}/{safe_dir}"

        info_hash, source_link = self._push_source_to_downloader(
            source_link,
            title=title,
            info_hash=info_hash,
            remote_save_path=remote_save_path,
            category=str(st.get("qb_category") or "cinema-hub"),
            combined_tags=combined_tags,
            proxy_url=proxy_url,
            proxy_enabled=proxy_enabled,
        )

        task = self.store.create_task(
            {
                "torrent_hash": info_hash,
                "torrent_tag": tag,
                "torrent_name": str(payload.get("torrent_name") or title),
                "media_type": media_type,
                "anime_kind": anime_kind,
                "tmdb_id": str(payload.get("tmdb_id") or ""),
                "bgm_id": str(payload.get("bgm_id") or ""),
                "subscription_id": int(payload.get("subscription_id") or 0),
                "title": title,
                "original_title": str(payload.get("original_title") or title),
                "year": str(payload.get("year") or ""),
                "poster_url": str(payload.get("poster_url") or ""),
                "season": int(payload["season"]) if payload.get("season") not in (None, "") else 1,
                "episode": int(payload.get("episode") or 0),
                "episode_offset": int(payload.get("episode_offset") or 0),
                "is_season_pack": payload.get("is_season_pack", False),
                "indexer_id": int(payload.get("indexer_id") or 0),
                "indexer_name": str(payload.get("indexer_name") or ""),
                "download_url": source_link,
                "save_path": local_save_path,
                "organize_mode": "move" if bool(st.get("qb_auto_delete_completed", True)) else "hardlink",
                "status": "downloading",
                "size_bytes": int(payload.get("size_bytes") or 0),
            }
        )
        return task

    def sync_and_organize_active_tasks(self) -> dict[str, Any]:
        """Poll qBittorrent for active tasks, update progress, and organize finished downloads."""
        active = self.store.list_active_tasks()
        if not active:
            return {"checked": 0, "organized": 0}
        st = self.store.get_settings()
        if not str(st.get("qb_url") or "").strip():
            return {"checked": 0, "organized": 0}

        qb = self._qb()
        qb_remote_root = str(st.get("qb_remote_root") or "/DOWNLOADS")
        qb_save_root = str(st.get("qb_save_root") or "/DOWNLOADS")
        organized_count = 0

        for task in active:
            try:
                torrents = []
                if task["torrent_hash"]:
                    torrents = qb.list_torrents(hashes=task["torrent_hash"])
                if not torrents and task["torrent_tag"]:
                    torrents = qb.list_torrents(tag=task["torrent_tag"])
                if not torrents and task["save_path"]:
                    remote_sp = _map_local_to_remote_path(task["save_path"], qb_save_root, qb_remote_root)
                    torrents = qb.list_torrents(save_path=remote_sp)
                if not torrents:
                    continue
                tor = torrents[0]
                thash = str(tor.get("hash") or task["torrent_hash"])
                prog = round(float(tor.get("progress") or 0.0) * 100.0, 1)
                size_b = int(tor.get("size") or task["size_bytes"] or 0)
                content_path = str(tor.get("content_path") or tor.get("save_path") or "")
                local_path = map_remote_path_to_local(content_path, qb_remote_root, qb_save_root) or task["save_path"]

                self.store.update_task(
                    task["id"],
                    torrent_hash=thash,
                    progress=prog,
                    size_bytes=size_b,
                    save_path=local_path,
                )

                if self._is_torrent_truly_complete(qb, tor):
                    org = self.run_organize_for_task(task["id"], override_source=local_path, _from_sync=True)
                    if not bool((org.get("result") or {}).get("skipped")):
                        organized_count += 1
                self._record_downloader_health(True)
            except DownloaderError as e:
                self._record_downloader_health(False, str(e))
                break
            except Exception as e:
                self.store.update_task(task["id"], error_msg=str(e)[:400])

        return {"checked": len(active), "organized": organized_count}

    def _is_torrent_truly_complete(self, qb: BaseDownloader, tor: dict[str, Any]) -> bool:
        state_l = str(tor.get("state") or "").strip().lower()
        if state_l in _UNSAFE_TRANSIT_STATES:
            return False

        prog = _float_or(tor.get("progress"), 0.0)
        if prog < 1.0 - 1e-9:
            return False

        if "amount_left" in tor and tor.get("amount_left") is not None:
            if _int_or(tor.get("amount_left"), 1) != 0:
                return False

        if not (bool(tor.get("done")) or state_l in _STABLE_DONE_STATES):
            return False

        thash = str(tor.get("hash") or "").strip().lower()
        get_files = getattr(qb, "get_files", None)
        if thash and callable(get_files):
            try:
                files = get_files(thash)
            except Exception:
                files = []
            if isinstance(files, list) and files:
                for item in files:
                    if not isinstance(item, dict):
                        return False
                    if _int_or(item.get("priority"), 1) <= 0:
                        continue
                    name = str(item.get("name") or "").strip().lower()
                    if name.endswith((".!qb", ".part", ".aria2")):
                        return False
                    if _float_or(item.get("progress"), 0.0) < 1.0 - 1e-9:
                        return False

        return True

    @staticmethod
    def _live_torrent_fields(tor: dict[str, Any]) -> dict[str, Any]:
        state = str(tor.get("state") or "")
        pct = round(_float_or(tor.get("progress"), 0.0) * 100.0, 1)
        pct = max(0.0, min(100.0, pct))
        dlspeed = _int_or(tor.get("dlspeed"), 0)
        upspeed = _int_or(tor.get("upspeed"), 0)
        num_seeds = _int_or(tor.get("num_seeds"), 0)
        num_leechs = _int_or(tor.get("num_leechs"), 0)
        eta = _int_or(tor.get("eta"), 0)
        label, hint, warning = _describe_dl_state(state, pct, dlspeed, num_seeds)
        raw_tags = tor.get("tags")
        if isinstance(raw_tags, list):
            tags = ",".join(str(x) for x in raw_tags if str(x).strip())
        elif raw_tags:
            tags = str(raw_tags)
        else:
            raw_labels = tor.get("labels")
            if isinstance(raw_labels, list):
                tags = ",".join(str(x) for x in raw_labels if str(x).strip())
            else:
                tags = str(raw_labels or "")
        return {
            "in_downloader": True,
            "orphan_in_downloader": False,
            "missing_in_downloader": False,
            "dl_state": state,
            "dl_state_label": label,
            "dl_hint": hint,
            "dl_warning": warning,
            "dlspeed": dlspeed,
            "upspeed": upspeed,
            "num_seeds": num_seeds,
            "num_leechs": num_leechs,
            "eta": eta,
            "tags": tags,
            "category": str(tor.get("category") or ""),
            "progress": pct,
            "size_bytes": _int_or(tor.get("size"), 0),
            "save_path": str(tor.get("save_path") or ""),
            "content_path": str(tor.get("content_path") or ""),
        }

    def list_channel_downloads(self, media_type: str) -> dict[str, Any]:
        mt = str(media_type or "").strip().lower()
        if mt not in CHANNEL_TAG_MAP:
            raise ValueError("不支持的媒体频道")
        st = self.store.get_settings()
        configured = bool(str(st.get("qb_url") or "").strip())
        channel_tags = _resolve_channel_tags(st)

        all_tasks = self.store.list_tasks(limit=300)
        tasks_by_hash: dict[str, dict[str, Any]] = {}
        tasks_by_tag: dict[str, dict[str, Any]] = {}
        for t in all_tasks:
            h = str(t.get("torrent_hash") or "").strip().lower()
            if h:
                tasks_by_hash[h] = t
            tg = str(t.get("torrent_tag") or "").strip().lower()
            if tg:
                tasks_by_tag[tg] = t
        channel_tasks = self.store.list_tasks(media_type=mt, limit=100)
        tasks_by_id = {int(t["id"]): t for t in channel_tasks}

        downloader_ok = True
        downloader_error = ""
        torrents: list[dict[str, Any]] = []
        if configured:
            try:
                torrents = self._qb().list_torrents()
            except Exception as e:
                downloader_ok = False
                downloader_error = str(e)
                torrents = []

        entries: list[dict[str, Any]] = []
        matched_task_ids: set[int] = set()
        if configured and downloader_ok:
            for tor in torrents:
                if not isinstance(tor, dict):
                    continue
                thash = str(tor.get("hash") or "").strip().lower()
                ch, matched = _classify_torrent_channel(
                    tor, tasks_by_hash, tasks_by_tag, channel_tag_map=channel_tags
                )
                if ch != mt:
                    continue
                live = self._live_torrent_fields(tor)
                task: dict[str, Any] | None = None
                if matched:
                    tid_m = _int_or(matched.get("id"), 0)
                    task = tasks_by_id.get(tid_m)
                if task is not None:
                    tid = int(task["id"])
                    matched_task_ids.add(tid)
                    entries.append(
                        {
                            "task_id": tid,
                            "title": str(task.get("title") or tor.get("name") or ""),
                            "torrent_name": str(task.get("torrent_name") or tor.get("name") or ""),
                            "torrent_hash": thash or str(task.get("torrent_hash") or "").lower(),
                            "torrent_tag": str(task.get("torrent_tag") or ""),
                            "status": str(task.get("status") or "downloading"),
                            "target_path": str(task.get("target_path") or ""),
                            "error_msg": str(task.get("error_msg") or ""),
                            "season": _int_or(task.get("season"), 0),
                            "episode": _int_or(task.get("episode"), 0),
                            "created_at": _int_or(task.get("created_at"), 0),
                            "updated_at": _int_or(task.get("updated_at"), 0),
                            "media_type": mt,
                            **live,
                        }
                    )
                else:
                    state_l = str(tor.get("state") or "").strip().lower()
                    done_states = {
                        "uploading", "stalledup", "pausedup", "stoppedup",
                        "queuedup", "forcedup", "seeding",
                    }
                    if state_l in ("error", "missingfiles"):
                        ostatus = "failed"
                    elif (
                        bool(tor.get("done"))
                        or live["progress"] >= 99.99
                        or state_l in done_states
                    ):
                        ostatus = "seeding"
                    else:
                        ostatus = "downloading"
                    entries.append(
                        {
                            "task_id": 0,
                            "title": str(tor.get("name") or tor.get("hash") or ""),
                            "torrent_name": str(tor.get("name") or ""),
                            "torrent_hash": thash,
                            "torrent_tag": "",
                            "status": ostatus,
                            "target_path": "",
                            "error_msg": "",
                            "season": 0,
                            "episode": 0,
                            "created_at": _int_or(tor.get("added_on"), 0),
                            "updated_at": 0,
                            "media_type": mt,
                            **live,
                            "orphan_in_downloader": True,
                        }
                    )

        for task in channel_tasks:
            tid = int(task["id"])
            if tid in matched_task_ids:
                continue
            status = str(task.get("status") or "")
            missing = bool(status in ("queued", "downloading") and downloader_ok)
            entries.append(
                {
                    "task_id": tid,
                    "title": str(task.get("title") or ""),
                    "torrent_name": str(task.get("torrent_name") or ""),
                    "torrent_hash": str(task.get("torrent_hash") or "").lower(),
                    "torrent_tag": str(task.get("torrent_tag") or ""),
                    "status": status,
                    "target_path": str(task.get("target_path") or ""),
                    "error_msg": str(task.get("error_msg") or ""),
                    "season": _int_or(task.get("season"), 0),
                    "episode": _int_or(task.get("episode"), 0),
                    "created_at": _int_or(task.get("created_at"), 0),
                    "updated_at": _int_or(task.get("updated_at"), 0),
                    "media_type": mt,
                    "in_downloader": False,
                    "orphan_in_downloader": False,
                    "missing_in_downloader": missing,
                    "dl_state": "",
                    "dl_state_label": "未在下载器中" if missing else "",
                    "dl_hint": (
                        "下载器中已找不到该任务（可能已被手动删除或未成功提交），可安全删除记录后重新搜索下载。"
                        if missing
                        else ""
                    ),
                    "dl_warning": missing,
                    "dlspeed": 0,
                    "upspeed": 0,
                    "num_seeds": 0,
                    "num_leechs": 0,
                    "eta": 0,
                    "tags": "",
                    "category": "",
                    "progress": max(0.0, min(100.0, _float_or(task.get("progress"), 0.0))),
                    "size_bytes": _int_or(task.get("size_bytes"), 0),
                    "save_path": str(task.get("save_path") or ""),
                    "content_path": "",
                }
            )

        def _tier(e: dict[str, Any]) -> int:
            status = str(e.get("status") or "")
            if bool(e.get("in_downloader")) and status != "organized":
                return 0
            if status == "organized":
                return 2
            return 1

        def _sort_key(e: dict[str, Any]) -> tuple[int, int, int]:
            tier = _tier(e)
            sub = 0
            if tier == 0:
                sub = 0 if (e.get("dl_warning") or e.get("orphan_in_downloader")) else 1
            ts = max(_int_or(e.get("updated_at"), 0), _int_or(e.get("created_at"), 0))
            return (tier, sub, -ts)

        entries.sort(key=_sort_key)

        counts = {
            "live_active": sum(
                1 for e in entries if bool(e.get("in_downloader")) and str(e.get("status") or "") != "organized"
            ),
            "warning": sum(
                1
                for e in entries
                if bool(e.get("dl_warning"))
                or str(e.get("status") or "") in ("failed", "manual")
                or bool(e.get("missing_in_downloader"))
            ),
            "organized": sum(1 for e in entries if str(e.get("status") or "") == "organized"),
            "orphan": sum(1 for e in entries if bool(e.get("orphan_in_downloader"))),
            "total": len(entries),
        }
        return {
            "media_type": mt,
            "channel_tag": channel_tags[mt],
            "auto_delete_completed": bool(st.get("qb_auto_delete_completed", True)),
            "auto_delete_organized_task": bool(st.get("auto_delete_organized_task", False)),
            "downloader_configured": configured,
            "downloader_ok": downloader_ok,
            "downloader_error": downloader_error,
            "counts": counts,
            "items": entries,
            "organize_logs": self.store.list_organize_logs(media_type=mt, limit=40),
        }

    def repush_task(self, task_id: int) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if not task:
            raise LookupError("下载任务不存在")
        source_link = str(task.get("download_url") or "").strip()
        if not source_link:
            raise ValueError("该任务缺少原始种子或磁力链接，无法重新推送")
        st = self.store.get_settings()
        proxy_enabled = bool(st.get("proxy_enabled"))
        proxy_url = str(st.get("proxy_url") or "").strip() if proxy_enabled else ""
        _validate_download_source(source_link, proxy_enabled=proxy_enabled)
        qb_remote_root = str(st.get("qb_remote_root") or "/DOWNLOADS").rstrip("/")
        qb_save_root = str(st.get("qb_save_root") or "/DOWNLOADS").rstrip("/")
        media_type = str(task.get("media_type") or "movie").lower()
        channel_tags = _resolve_channel_tags(st)
        channel_tag = channel_tags.get(media_type, channel_tags["movie"])
        tag = str(task.get("torrent_tag") or f"cmhub-{uuid.uuid4().hex[:10]}")
        combined_tags = f"{channel_tag},{tag}"
        remote_save_path = _map_local_to_remote_path(str(task.get("save_path") or ""), qb_save_root, qb_remote_root)
        if not remote_save_path:
            safe_dir = sanitize_segment(f"{media_type}_{task.get('title') or 'item'}_{tag[-6:]}")[:90]
            remote_save_path = f"{qb_remote_root}/{safe_dir}"

        resolved_hash, _effective_source_link = self._push_source_to_downloader(
            source_link,
            title=str(task.get("title") or ""),
            info_hash=str(task.get("torrent_hash") or ""),
            remote_save_path=remote_save_path,
            category=str(st.get("qb_category") or "cinema-hub"),
            combined_tags=combined_tags,
            proxy_url=proxy_url,
            proxy_enabled=proxy_enabled,
        )
        updated = self.store.update_task(
            task_id,
            status="downloading",
            error_msg="",
            torrent_hash=resolved_hash,
            torrent_tag=tag,
        )
        return updated or {}

    def delete_downloader_torrent(
        self,
        torrent_hash: str,
        *,
        delete_files: bool = False,
        task_id: int = 0,
    ) -> dict[str, Any]:
        h = str(torrent_hash or "").strip()
        if not h:
            raise ValueError("缺少有效的种子哈希")
        self._qb().delete_torrents(h, delete_files=bool(delete_files))
        task_deleted = False
        if int(task_id or 0) > 0:
            task_deleted = self.store.delete_task(int(task_id))
        return {"ok": True, "hash": h, "task_deleted": task_deleted}

    def boost_torrent_trackers(self, torrent_hash: str) -> dict[str, Any]:
        h = str(torrent_hash or "").strip()
        if not h:
            raise ValueError("缺少有效的种子哈希")
        qb = self._qb()
        if not hasattr(qb, "add_trackers"):
            raise ValueError("当前下载器不支持在线补充 TRACKER")
        st = self.store.get_settings()
        proxy_url = str(st.get("proxy_url") or "").strip() if st.get("proxy_enabled") else ""
        trackers = get_public_trackers(proxy_url, fetch_remote=True)
        qb.add_trackers(h, trackers)  # type: ignore[attr-defined]
        return {
            "ok": True,
            "hash": h,
            "added": len(trackers),
            "message": f"已注入 {len(trackers)} 条公共 TRACKER",
        }

    @staticmethod
    def _skipped_organize_result(task: dict[str, Any]) -> dict[str, Any]:
        status = str(task.get("status") or "")
        return {
            "task": task,
            "result": {
                "ok": status == "organized",
                "partial": status == "manual",
                "unmatched": [],
                "files": task.get("files") or [],
                "target_path": task.get("target_path") or "",
                "skipped": True,
            },
        }

    def run_organize_for_task(
        self, task_id: int, *, override_source: str = "", _from_sync: bool = False
    ) -> dict[str, Any]:
        with self._organize_lock:
            task = self.store.get_task(task_id)
            if not task:
                raise ValueError("下载任务不存在")
            is_active_download = task["status"] in ("queued", "downloading")
            if is_active_download and not _from_sync:
                raise ValueError("任务尚在下载中，请等待下载完成后再执行整理")
            if not is_active_download and (_from_sync or task["status"] in ("organized", "organizing")):
                # Sync must never overwrite a task another sync/manual organize already finalized.
                return self._skipped_organize_result(task)
            src = override_source or task["save_path"]
            self.store.update_task(task_id, status="organizing", error_msg="")
            try:
                st = self.store.get_settings()
                auto_delete_torrent = bool(st.get("qb_auto_delete_completed", True))
                auto_delete_task_row = bool(st.get("auto_delete_organized_task", False))
                transfer_mode = "move" if auto_delete_torrent else "hardlink"
                if (
                    transfer_mode == "move"
                    and task.get("torrent_hash")
                    and str(st.get("qb_url") or "").strip()
                ):
                    try:
                        self._qb().pause_torrents(str(task["torrent_hash"]))
                    except Exception:
                        pass
                    time.sleep(0.5)
                try:
                    res = self.organizer.organize_task(task, src, mode=transfer_mode, cleanup_source=False)
                except TypeError:
                    res = self.organizer.organize_task(task, src, mode=transfer_mode)
                new_status = "organized" if res["ok"] else ("manual" if res["partial"] else "failed")
                err = f"有 {len(res['unmatched'])} 个文件未识别集号，需手动核对" if res["unmatched"] else ""
                updated = self.store.update_task(
                    task_id,
                    status=new_status,
                    progress=100.0,
                    target_path=res["target_path"],
                    files=res["files"],
                    organize_mode=transfer_mode,
                    error_msg=err,
                )
                task_deleted = False
                if new_status == "organized":
                    self._schedule_media_server_refresh()
                    try:
                        sub_id = int(task.get("subscription_id") or 0)
                        ep = int(task.get("episode") or 0)
                        if sub_id > 0 and ep > 0:
                            sub = self.store.get_subscription(sub_id)
                            if sub and ep > int(sub.get("current_episode") or 0):
                                self.store.update_subscription(sub_id, {"current_episode": ep})
                    except Exception:
                        pass

                # C1 6-guardrail download directory cleanup:
                # 1) move + organized + >=1 file + 0 unmatched
                can_cleanup = (
                    transfer_mode == "move"
                    and new_status == "organized"
                    and len(res.get("files") or []) > 0
                    and len(res.get("unmatched") or []) == 0
                )
                # 2) Verify all target files exist and size > 0 BEFORE removing torrent or cleaning source
                dst_verified = False
                if new_status == "organized" and len(res.get("files") or []) > 0:
                    verify_fn = getattr(self.organizer, "verify_target_files", None)
                    if callable(verify_fn):
                        dst_verified, bad_dst = verify_fn(res["files"])
                    else:
                        bad_dst = ""
                        dst_verified = all(
                            bool(e.get("dst")) and os.path.exists(str(e["dst"])) and os.path.getsize(str(e["dst"])) > 0
                            for e in res["files"]
                        )
                    if not dst_verified:
                        can_cleanup = False
                        res["cleaned_source"] = False
                        try:
                            self.store.add_organize_log(
                                task_id,
                                task["media_type"],
                                task["anime_kind"],
                                src,
                                bad_dst or res.get("target_path") or "",
                                "cleanup",
                                "warn",
                                f"落盘二次复核失败，放弃清理下载目录: {bad_dst or '目标文件缺失或为空'}",
                            )
                        except Exception:
                            pass

                # 3) Remove finished torrent entry from downloader first (keep files until cleanup runs)
                #    so open file handles are released before disk cleanup.
                if (
                    new_status == "organized"
                    and dst_verified
                    and task.get("torrent_hash")
                    and str(st.get("qb_url") or "").strip()
                    and auto_delete_torrent
                ):
                    try:
                        self._qb().delete_torrents(str(task["torrent_hash"]), delete_files=False)
                        if can_cleanup:
                            time.sleep(0.3)
                    except Exception:
                        pass

                # 4-6) Sandbox, cross-task collision check, cleanup, and logging (never roll back organized status)
                if can_cleanup:
                    try:
                        cleanup_fn = getattr(self.organizer, "cleanup_organized_source", None)
                        if callable(cleanup_fn):
                            cleanup_info = cleanup_fn(task, src, res, settings=st)
                            res["cleaned_source"] = bool(cleanup_info.get("cleaned", False))
                            res["cleanup"] = cleanup_info
                    except Exception as clean_err:
                        res["cleaned_source"] = False
                        try:
                            self.store.add_organize_log(
                                task_id,
                                task["media_type"],
                                task["anime_kind"],
                                src,
                                res.get("target_path") or "",
                                "cleanup",
                                "error",
                                f"清理下载目录失败（已保留入库结果）: {str(clean_err)[:300]}",
                            )
                        except Exception:
                            pass
                elif "cleaned_source" not in res:
                    res["cleaned_source"] = False

                if new_status == "organized" and st.get("ntfy_enabled"):
                    send_notification(
                        st,
                        f"整理入库: {task['title']}",
                        f"分类: {task['media_type'].upper()}\n文件数: {len(res['files'])}\n目标: {res['target_path']}",
                    )
                elif new_status in ("failed", "manual") and st.get("ntfy_enabled"):
                    send_notification(
                        st,
                        f"整理异常: {task['title']}",
                        f"状态: {new_status.upper()}\n来源: {src}\n原因: {err or '未找到可迁移视频文件，请前往正在下载面板排查。'}",
                    )
                if new_status == "organized" and auto_delete_task_row:
                    self.store.delete_task(task_id)
                    task_deleted = True
                return {"task": updated, "result": res, "task_deleted": task_deleted}
            except IncompleteSourceError as inc_err:
                if _from_sync:
                    updated = self.store.update_task(
                        task_id,
                        status="downloading",
                        error_msg=str(inc_err)[:400],
                    )
                    return {
                        "task": updated,
                        "result": {
                            "ok": False,
                            "partial": False,
                            "skipped": True,
                            "deferred": True,
                            "files": [],
                            "unmatched": [],
                            "target_path": "",
                        },
                        "task_deleted": False,
                    }
                self.store.update_task(task_id, status="downloading")
                raise ValueError(str(inc_err))
            except Exception as e:
                self.store.add_organize_log(
                    task_id, task["media_type"], task["anime_kind"], src, "", task["organize_mode"], "error", str(e)
                )
                self.store.update_task(task_id, status="failed", error_msg=str(e)[:400])
                try:
                    st = self.store.get_settings()
                    if st.get("ntfy_enabled"):
                        send_notification(
                            st,
                            f"整理失败: {task['title']}",
                            f"来源: {src}\n错误: {str(e)[:220]}",
                        )
                except Exception:
                    pass
                raise
