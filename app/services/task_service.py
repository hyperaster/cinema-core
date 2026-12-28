# -*- coding: utf-8 -*-
"""Task service: Ani-RSS metadata-bound download creation, qBittorrent polling, and unified organizing."""
from __future__ import annotations

import base64
import ipaddress
import re
import socket
import threading
import time
import uuid
from typing import Any
from urllib.parse import urlsplit

from app.core.http_client import http_request
from app.core.notify import send_ntfy
from app.db import DataStore
from app.downloader.base import BaseDownloader, DownloaderError, map_remote_path_to_local
from app.downloader.factory import create_downloader
from app.organizer.engine import OrganizerEngine
from app.organizer.templates import sanitize_segment

_MAGNET_HASH_RE = re.compile(r"btih:([A-Fa-f0-9]{40}|[A-Z2-7]{32})", re.I)


def _validate_download_source(link: str) -> None:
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
        # Hostname: resolve and reject if any resolved address is non-global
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


def _map_local_to_remote_path(local_path: str, local_root: str, remote_root: str) -> str:
    lp = (local_path or "").strip()
    if not lp:
        return ""
    l_root = (local_root or "").rstrip("/")
    r_root = (remote_root or "").rstrip("/")
    if l_root and r_root and l_root != r_root and (lp == l_root or lp.startswith(l_root + "/")):
        return r_root + lp[len(l_root) :]
    return lp


class TaskService:
    def __init__(self, store: DataStore):
        self.store = store
        self.organizer = OrganizerEngine(store)
        self._organize_lock = threading.Lock()
        self._dl_lock = threading.Lock()
        self._dl_healthy: bool | None = None
        self._dl_error: str = ""
        self._dl_checked_at: int = 0
        self._dl_fail_streak: int = 0
        self._dl_alert_sent: bool = False

    def _qb(self) -> BaseDownloader:
        return create_downloader(self.store.get_settings())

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
                    send_ntfy(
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
        source_link = magnet_url or download_url
        if not source_link:
            raise ValueError("缺少有效的种子或磁力链接")
        if magnet_url and not magnet_url.lower().startswith("magnet:"):
            raise ValueError("磁力链接格式无效")
        if download_url and not download_url.lower().startswith(("http://", "https://")):
            raise ValueError("种子下载链接必须以 http:// 或 https:// 开头")
        _validate_download_source(source_link)

        tag = f"cmhub-{uuid.uuid4().hex[:10]}"
        info_hash = str(payload.get("info_hash") or "").strip().lower()
        if not info_hash and source_link.startswith("magnet:"):
            info_hash = _extract_magnet_hex_hash(source_link)

        # Dedicated subdirectory under /DOWNLOADS so each bound task stays isolated
        qb_remote_root = str(st.get("qb_remote_root") or "/DOWNLOADS").rstrip("/")
        qb_save_root = str(st.get("qb_save_root") or "/DOWNLOADS").rstrip("/")
        safe_dir = sanitize_segment(f"{media_type}_{title}_{tag[-6:]}")[:90]
        remote_save_path = f"{qb_remote_root}/{safe_dir}"
        local_save_path = f"{qb_save_root}/{safe_dir}"

        qb = self._qb()
        torrent_bytes: bytes | None = None
        if not source_link.startswith("magnet:"):
            # Pre-fetch .torrent through optional proxy so qBittorrent doesn't need proxy access
            proxy_url = str(st.get("proxy_url") or "").strip() if st.get("proxy_enabled") else ""
            try:
                resp = http_request(source_link, proxy_url=proxy_url, timeout=20)
                if resp.body and resp.body.startswith(b"d"):
                    torrent_bytes = resp.body
            except Exception:
                torrent_bytes = None

        try:
            added_ref = qb.add_torrent(
                urls="" if torrent_bytes else source_link,
                torrent_bytes=torrent_bytes,
                save_path=remote_save_path,
                category=str(st.get("qb_category") or "cinema-hub"),
                tags=tag,
            )
        except DownloaderError as e:
            # qBittorrent returns HTTP 409 when the hash already exists (e.g. an earlier
            # attempt added it but the task row was never saved). Adopt it by its known hash.
            if "HTTP 409" in str(e) and info_hash:
                added_ref = info_hash
            else:
                raise
        if not info_hash and added_ref and added_ref.lower() not in ("ok.", "ok"):
            info_hash = added_ref.strip().lower()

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
                "is_season_pack": bool(payload.get("is_season_pack", False)),
                "indexer_id": int(payload.get("indexer_id") or 0),
                "indexer_name": str(payload.get("indexer_name") or ""),
                "download_url": source_link,
                "save_path": local_save_path,
                "organize_mode": "move",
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
                state = str(tor.get("state") or "")

                self.store.update_task(
                    task["id"],
                    torrent_hash=thash,
                    progress=prog,
                    size_bytes=size_b,
                    save_path=local_path,
                )

                is_done = bool(tor.get("done")) or float(tor.get("progress") or 0.0) >= 0.9999 or state in (
                    "uploading", "stalledUP", "pausedUP", "stoppedUP", "queuedUP", "forcedUP", "checkingUP"
                )
                if is_done:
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
                res = self.organizer.organize_task(task, src)
                new_status = "organized" if res["ok"] else ("manual" if res["partial"] else "failed")
                err = f"有 {len(res['unmatched'])} 个文件未识别集号，需手动核对" if res["unmatched"] else ""
                updated = self.store.update_task(
                    task_id,
                    status=new_status,
                    progress=100.0,
                    target_path=res["target_path"],
                    files=res["files"],
                    error_msg=err,
                )
                st = self.store.get_settings()
                # Automatically remove the finished torrent entry from downloader (keep moved library files intact)
                # so qBittorrent / Transmission / Aria2 / Deluge do not retain broken red-X missing-file tasks.
                if new_status == "organized" and task.get("torrent_hash") and str(st.get("qb_url") or "").strip():
                    try:
                        self._qb().delete_torrents(str(task["torrent_hash"]), delete_files=False)
                    except Exception:
                        pass
                if new_status == "organized" and st.get("ntfy_enabled"):
                    send_ntfy(
                        st,
                        f"整理入库: {task['title']}",
                        f"分类: {task['media_type'].upper()}\n文件数: {len(res['files'])}\n目标: {res['target_path']}",
                    )
                elif new_status in ("failed", "manual") and st.get("ntfy_enabled"):
                    send_ntfy(
                        st,
                        f"整理异常: {task['title']}",
                        f"状态: {new_status.upper()}\n来源: {src}\n原因: {err or '未找到可迁移视频文件，请前往后台任务弹窗排查。'}",
                    )
                return {"task": updated, "result": res}
            except Exception as e:
                self.store.add_organize_log(
                    task_id, task["media_type"], task["anime_kind"], src, "", task["organize_mode"], "error", str(e)
                )
                self.store.update_task(task_id, status="failed", error_msg=str(e)[:400])
                try:
                    st = self.store.get_settings()
                    if st.get("ntfy_enabled"):
                        send_ntfy(
                            st,
                            f"整理失败: {task['title']}",
                            f"来源: {src}\n错误: {str(e)[:220]}",
                        )
                except Exception:
                    pass
                raise
