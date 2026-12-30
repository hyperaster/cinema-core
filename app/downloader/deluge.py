# -*- coding: utf-8 -*-
"""Pure Python 3.12 Deluge WebUI JSON-RPC client."""
from __future__ import annotations

import base64
import gzip
import http.cookiejar
import json
import os
import urllib.request
from typing import Any

from app.downloader.base import BaseDownloader, DownloaderError


class DelugeClient(BaseDownloader):
    kind = "deluge"

    def __init__(self, base_url: str, password: str = "", timeout: int = 15):
        raw = (base_url or "").strip().rstrip("/")
        if raw and not raw.endswith("/json"):
            raw = f"{raw}/json"
        self.rpc_url = raw
        self.password = password or ""
        self.timeout = timeout
        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self._jar),
        )
        self._req_id = 0
        self._authed = False

    def _call(
        self,
        method: str,
        params: list[Any] | None = None,
        auth_check: bool = True,
        retry_auth: bool = True,
    ) -> Any:
        if not self.rpc_url:
            raise DownloaderError("未配置 DELUGE WEBUI 地址，请前往系统设置填写")
        if auth_check and not self._authed:
            self.login()
        self._req_id += 1
        body = json.dumps({"id": self._req_id, "method": method, "params": params or []}).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=body,
            headers={"Content-Type": "application/json", "Accept-Encoding": "gzip"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                data = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception as e:
            raise DownloaderError(f"连接 DELUGE 失败: {e}")
        if data.get("error"):
            err = data["error"]
            if auth_check and retry_auth and "not authenticated" in str(err).lower():
                self._authed = False
                self.login()
                return self._call(method, params, auth_check=auth_check, retry_auth=False)
            raise DownloaderError(f"DELUGE RPC 错误: {err}")
        return data.get("result")

    def login(self) -> None:
        ok = self._call("auth.login", [self.password], auth_check=False)
        if not ok:
            raise DownloaderError("DELUGE WEBUI 登录失败，请检查密码")
        self._authed = True

    def test(self) -> dict[str, Any]:
        self._authed = False
        self.login()
        ver = str(self._call("daemon.info") or "UNKNOWN")
        return {"ok": True, "version": ver, "message": f"DELUGE {ver} 连通正常"}

    def add_torrent(
        self,
        *,
        urls: str = "",
        torrent_bytes: bytes | None = None,
        save_path: str = "",
        category: str = "",
        tags: str = "",
    ) -> str:
        opts: dict[str, Any] = {}
        if save_path:
            opts["download_location"] = save_path
        if torrent_bytes:
            b64 = base64.b64encode(torrent_bytes).decode("ascii")
            tid = self._call("core.add_torrent_file", ["task.torrent", b64, opts])
            return str(tid or "Ok.")
        if urls.startswith("magnet:"):
            tid = self._call("core.add_torrent_magnet", [urls, opts])
            return str(tid or "Ok.")
        if urls:
            tid = self._call("core.add_torrent_url", [urls, opts])
            return str(tid or "Ok.")
        raise DownloaderError("缺少有效种子或磁力链接")

    def list_torrents(
        self,
        *,
        tag: str = "",
        hashes: str = "",
        category: str = "",
        save_path: str = "",
    ) -> list[dict[str, Any]]:
        want_sp = save_path.rstrip("/") if save_path else ""
        # Deluge WebUI core API has no built-in tag filter; avoid matching unrelated torrents on tag-only queries
        if tag and not hashes and not want_sp:
            return []
        flt: dict[str, Any] = {}
        if hashes:
            flt["id"] = [h.strip().lower() for h in hashes.split("|") if h.strip()]
        keys = ["name", "progress", "total_size", "save_path", "state", "is_finished"]
        res = self._call("core.get_torrents_status", [flt, keys]) or {}
        out: list[dict[str, Any]] = []
        for ih, t in res.items():
            if not isinstance(t, dict):
                continue
            sp = str(t.get("save_path") or "")
            if want_sp and sp.rstrip("/") != want_sp:
                continue
            pct = float(t.get("progress") or 0.0) / 100.0
            state = str(t.get("state") or "")
            done = pct >= 0.9999 or bool(t.get("is_finished")) or state.lower() == "seeding"
            nm = str(t.get("name") or "")
            out.append({
                "hash": str(ih).lower(),
                "progress": pct,
                "size": int(t.get("total_size") or 0),
                "save_path": sp,
                "content_path": os.path.join(sp, nm) if (sp and nm) else sp,
                "state": "uploading" if done else "downloading",
                "done": done,
            })
        return out

    def delete_torrents(self, hashes: str, delete_files: bool = False) -> None:
        for h in hashes.split("|"):
            h = h.strip().lower()
            if h:
                self._call("core.remove_torrent", [h, bool(delete_files)])

    def pause_torrents(self, hashes: str) -> None:
        for h in hashes.split("|"):
            h = h.strip().lower()
            if h:
                self._call("core.pause_torrent", [h])
