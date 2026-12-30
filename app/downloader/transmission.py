# -*- coding: utf-8 -*-
"""Pure Python 3.12 Transmission RPC client (automatic X-Transmission-Session-Id handshake)."""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from typing import Any

from app.downloader.base import BaseDownloader, DownloaderError


class TransmissionClient(BaseDownloader):
    kind = "transmission"

    def __init__(self, base_url: str, username: str = "", password: str = "", timeout: int = 15):
        raw = (base_url or "").strip().rstrip("/")
        if raw and not raw.endswith("/transmission/rpc"):
            raw = f"{raw}/transmission/rpc"
        self.rpc_url = raw
        self.username = (username or "").strip()
        self.password = password or ""
        self.timeout = timeout
        self._session_id = ""
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self._session_id:
            h["X-Transmission-Session-Id"] = self._session_id
        if self.username or self.password:
            tok = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
            h["Authorization"] = f"Basic {tok}"
        return h

    def _rpc(self, method: str, arguments: dict[str, Any] | None = None, retry: bool = True) -> dict[str, Any]:
        if not self.rpc_url:
            raise DownloaderError("未配置 TRANSMISSION 地址，请前往系统设置填写")
        payload = json.dumps({"method": method, "arguments": arguments or {}}).encode("utf-8")
        req = urllib.request.Request(self.rpc_url, data=payload, headers=self._headers(), method="POST")
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            if e.code == 409 and retry:
                sid = e.headers.get("X-Transmission-Session-Id") or ""
                if sid:
                    self._session_id = sid
                    return self._rpc(method, arguments, retry=False)
            if e.code == 401:
                raise DownloaderError("TRANSMISSION 认证失败，请检查账号和密码")
            raise DownloaderError(f"TRANSMISSION HTTP {e.code}: {e.reason}")
        except Exception as e:
            raise DownloaderError(f"连接 TRANSMISSION 失败: {e}")

        if data.get("result") != "success":
            raise DownloaderError(f"TRANSMISSION RPC 失败: {data.get('result')}")
        return data.get("arguments") or {}

    def test(self) -> dict[str, Any]:
        args = self._rpc("session-get")
        ver = str(args.get("version") or "UNKNOWN")
        rpc_ver = str(args.get("rpc-version") or "")
        return {
            "ok": True,
            "version": ver,
            "message": f"TRANSMISSION {ver} (RPC {rpc_ver}) 连通正常",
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
        args: dict[str, Any] = {}
        if torrent_bytes:
            args["metainfo"] = base64.b64encode(torrent_bytes).decode("ascii")
        elif urls:
            args["filename"] = urls
        else:
            raise DownloaderError("缺少有效种子或磁力链接")
        if save_path:
            args["download-dir"] = save_path
        labels = [x.strip() for x in [category, *tags.split(",")] if x.strip()]
        if labels:
            args["labels"] = labels
        res = self._rpc("torrent-add", args)
        added = res.get("torrent-added") or res.get("torrent-duplicate") or {}
        return str(added.get("hashString") or "Ok.")

    def list_torrents(
        self,
        *,
        tag: str = "",
        hashes: str = "",
        category: str = "",
        save_path: str = "",
    ) -> list[dict[str, Any]]:
        args: dict[str, Any] = {
            "fields": [
                "id",
                "hashString",
                "name",
                "percentDone",
                "totalSize",
                "downloadDir",
                "status",
                "labels",
                "isFinished",
                "rateDownload",
                "rateUpload",
                "eta",
            ],
        }
        if hashes:
            args["ids"] = [h.strip().lower() for h in hashes.split("|") if h.strip()]
        res = self._rpc("torrent-get", args)
        want_sp = save_path.rstrip("/") if save_path else ""
        out: list[dict[str, Any]] = []
        for t in res.get("torrents") or []:
            labels = [str(x) for x in (t.get("labels") or [])]
            ddir = str(t.get("downloadDir") or "")
            if tag and tag not in labels:
                continue
            if category and category not in labels:
                continue
            if want_sp and ddir.rstrip("/") != want_sp:
                continue
            name = str(t.get("name") or "")
            pct = float(t.get("percentDone") or 0.0)
            st_code = int(t.get("status") or 0)
            done = pct >= 0.9999 or bool(t.get("isFinished")) or st_code in (5, 6)
            out.append({
                "hash": str(t.get("hashString") or "").lower(),
                "name": name,
                "progress": pct,
                "size": int(t.get("totalSize") or 0),
                "save_path": ddir,
                "content_path": os.path.join(ddir, name) if (ddir and name) else ddir,
                "state": "uploading" if done else "downloading",
                "done": done,
                "labels": labels,
                "tags": ",".join(labels),
                "dlspeed": int(t.get("rateDownload") or 0),
                "upspeed": int(t.get("rateUpload") or 0),
                "eta": int(t.get("eta") or 0),
            })
        return out

    def delete_torrents(self, hashes: str, delete_files: bool = False) -> None:
        ids = [h.strip().lower() for h in hashes.split("|") if h.strip()]
        if ids:
            self._rpc("torrent-remove", {"ids": ids, "delete-local-data": bool(delete_files)})

    def pause_torrents(self, hashes: str) -> None:
        ids = [h.strip().lower() for h in hashes.split("|") if h.strip()]
        if ids:
            self._rpc("torrent-stop", {"ids": ids})
