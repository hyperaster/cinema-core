# -*- coding: utf-8 -*-
"""Pure Python 3.12 qBittorrent v4/v5 WebAPI client (zero external dependencies)."""
from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

from app.downloader.base import BaseDownloader, DownloaderError


class QBittorrentClient(BaseDownloader):
    """Thread-safe lightweight qBittorrent WebAPI v2 client."""

    kind = "qbittorrent"

    def __init__(self, base_url: str, username: str = "", password: str = "", timeout: int = 15):
        self.base_url = (base_url or "").strip().rstrip("/")
        self.username = (username or "").strip()
        self.password = password or ""
        self.timeout = timeout
        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),  # Direct LAN/container connection
            urllib.request.HTTPCookieProcessor(self._jar),
        )
        self._authed = False

    def _ensure_url(self) -> str:
        if not self.base_url:
            raise DownloaderError("未配置 QBITTORRENT 地址，请前往系统设置填写")
        return self.base_url

    def login(self) -> None:
        base = self._ensure_url()
        if not self.username and not self.password:
            self._authed = True
            return
        body = urllib.parse.urlencode(
            {"username": self.username, "password": self.password}
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/api/v2/auth/login",
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": base,
                "Origin": base,
            },
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                status = int(getattr(resp, "status", 200))
                txt = resp.read().decode("utf-8", errors="replace").strip()
                # qBittorrent v4/v5.0 returns 200 "Ok."; qBittorrent v5.1+ returns 204 empty body + Set-Cookie
                if status == 204 or txt.lower() in ("ok.", "ok"):
                    self._authed = True
                    return
                raise DownloaderError(f"QBITTORRENT 登录失败: {txt or '凭证无效'}")
        except DownloaderError:
            raise
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise DownloaderError(f"QBITTORRENT 登录失败: 账号或密码错误 (HTTP {e.code})")
            raise DownloaderError(f"连接 QBITTORRENT 失败: {e}")
        except Exception as e:
            raise DownloaderError(f"连接 QBITTORRENT 失败: {e}")

    def _call(
        self,
        path: str,
        *,
        method: str = "GET",
        params: dict[str, Any] | None = None,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        retry_auth: bool = True,
    ) -> bytes:
        base = self._ensure_url()
        if not self._authed:
            self.login()
        url = f"{base}{path}"
        if params:
            q = urllib.parse.urlencode(
                [(k, v) for k, v in params.items() if v is not None and v != ""]
            )
            if q:
                url = f"{url}?{q}"
        req_headers = {"Referer": base, "Origin": base}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 403 and retry_auth:
                self._authed = False
                self.login()
                return self._call(path, method=method, params=params, data=data, headers=headers, retry_auth=False)
            err = DownloaderError(f"QBITTORRENT HTTP {e.code}: {e.reason}")
            err.status_code = e.code  # type: ignore[attr-defined]
            raise err
        except Exception as e:
            raise DownloaderError(f"QBITTORRENT 请求失败: {e}")

    def test(self) -> dict[str, Any]:
        self._authed = False
        self.login()
        ver = self._call("/api/v2/app/version").decode("utf-8", errors="replace").strip()
        api_ver = self._call("/api/v2/app/webapiVersion").decode("utf-8", errors="replace").strip()
        return {
            "ok": True,
            "version": ver,
            "webapi_version": api_ver,
            "message": f"QBITTORRENT {ver} (WEBAPI {api_ver}) 连通正常",
        }

    def add_torrent(
        self,
        *,
        urls: str = "",
        torrent_bytes: bytes | None = None,
        save_path: str = "",
        category: str = "",
        tags: str = "",
    ) -> str:
        boundary = f"----CinemaHubBoundary{uuid.uuid4().hex}"
        parts: list[bytes] = []

        def add_field(name: str, value: str) -> None:
            parts.append(
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n".encode("utf-8")
            )

        if urls:
            add_field("urls", urls)
        if save_path:
            add_field("savepath", save_path)
            add_field("autoTMM", "false")
        if category:
            add_field("category", category)
        if tags:
            add_field("tags", tags)
        if torrent_bytes:
            parts.append(
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="torrents"; filename="task.torrent"\r\n'
                f"Content-Type: application/x-bittorrent\r\n\r\n".encode("utf-8")
                + torrent_bytes
                + b"\r\n"
            )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        payload = b"".join(parts)

        raw = self._call(
            "/api/v2/torrents/add",
            method="POST",
            data=payload,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        txt = raw.decode("utf-8", errors="replace").strip()
        # qBittorrent <= 5.2 returns plain "Ok."; v5.3+ returns JSON with add result counters.
        if not txt or txt.lower() in ("ok.", "ok"):
            return txt or "Ok."
        try:
            info = json.loads(txt)
        except (TypeError, ValueError):
            raise DownloaderError(f"添加种子失败: {txt[:300]}")
        if isinstance(info, dict):
            ids = info.get("added_torrent_ids")
            if isinstance(ids, list):
                for item in ids:
                    if isinstance(item, str) and item.strip():
                        return item.strip().lower()
            success = info.get("success_count")
            pending = info.get("pending_count")
            failed = info.get("failure_count")
            if isinstance(success, int) and success > 0:
                return "Ok."
            if isinstance(pending, int) and pending > 0 and not (isinstance(failed, int) and failed > 0):
                return "Ok."
        raise DownloaderError(f"添加种子失败: {txt[:300]}")

    def add_tags(self, hashes: str, tags: str) -> None:
        body = urllib.parse.urlencode({"hashes": hashes, "tags": tags}).encode("utf-8")
        self._call(
            "/api/v2/torrents/addTags",
            method="POST",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

    def add_trackers(self, torrent_hash: str, trackers: list[str]) -> None:
        urls = "\n".join(str(t).strip() for t in (trackers or []) if str(t).strip())
        if not torrent_hash or not urls:
            return
        body = urllib.parse.urlencode({"hash": torrent_hash, "urls": urls}).encode("utf-8")
        self._call(
            "/api/v2/torrents/addTrackers",
            method="POST",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

    def list_torrents(
        self,
        *,
        tag: str = "",
        hashes: str = "",
        category: str = "",
        save_path: str = "",
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {}
        if tag:
            params["tag"] = tag
        if hashes:
            params["hashes"] = hashes
        if category:
            params["category"] = category
        raw = self._call("/api/v2/torrents/info", params=params)
        data = json.loads(raw.decode("utf-8", errors="replace"))
        rows = data if isinstance(data, list) else []
        if save_path:
            want_sp = save_path.rstrip("/")
            rows = [
                r for r in rows
                if isinstance(r, dict) and str(r.get("save_path") or "").rstrip("/") == want_sp
            ]
        return rows

    def get_files(self, torrent_hash: str) -> list[dict[str, Any]]:
        raw = self._call("/api/v2/torrents/files", params={"hash": torrent_hash})
        data = json.loads(raw.decode("utf-8", errors="replace"))
        return data if isinstance(data, list) else []

    def delete_torrents(self, hashes: str, delete_files: bool = False) -> None:
        body = urllib.parse.urlencode(
            {"hashes": hashes, "deleteFiles": "true" if delete_files else "false"}
        ).encode("utf-8")
        self._call(
            "/api/v2/torrents/delete",
            method="POST",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

    def pause_torrents(self, hashes: str) -> None:
        body = urllib.parse.urlencode({"hashes": hashes}).encode("utf-8")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        try:
            self._call(
                "/api/v2/torrents/stop",
                method="POST",
                data=body,
                headers=headers,
            )
        except DownloaderError as e:
            if getattr(e, "status_code", None) != 404 and "HTTP 404" not in str(e):
                raise
            self._call(
                "/api/v2/torrents/pause",
                method="POST",
                data=body,
                headers=headers,
            )
