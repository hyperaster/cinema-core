# -*- coding: utf-8 -*-
"""Pure Python 3.12 qBittorrent v4/v5 WebAPI client (zero external dependencies)."""
from __future__ import annotations

import http.cookiejar
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any


class DownloaderError(RuntimeError):
    pass


class QBittorrentClient:
    """Thread-safe lightweight qBittorrent WebAPI v2 client."""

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
            raise DownloaderError(f"QBITTORRENT HTTP {e.code}: {e.reason}")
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
        if txt and txt.lower() not in ("ok.", "ok"):
            raise DownloaderError(f"添加种子失败: {txt}")
        return txt or "Ok."

    def list_torrents(self, *, tag: str = "", hashes: str = "", category: str = "") -> list[dict[str, Any]]:
        params: dict[str, str] = {}
        if tag:
            params["tag"] = tag
        if hashes:
            params["hashes"] = hashes
        if category:
            params["category"] = category
        raw = self._call("/api/v2/torrents/info", params=params)
        data = json.loads(raw.decode("utf-8", errors="replace"))
        return data if isinstance(data, list) else []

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


def map_remote_path_to_local(remote_path: str, qb_remote_root: str, qb_save_root: str) -> str:
    """Translate qBittorrent reported path into local container filesystem path."""
    rp = (remote_path or "").strip()
    if not rp:
        return ""
    r_root = (qb_remote_root or "").rstrip("/")
    l_root = (qb_save_root or "").rstrip("/")
    if r_root and l_root and r_root != l_root and (rp == r_root or rp.startswith(r_root + "/")):
        return l_root + rp[len(r_root) :]
    return os.path.normpath(rp)
