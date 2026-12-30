# -*- coding: utf-8 -*-
"""Pure Python 3.12 Aria2 JSON-RPC client."""
from __future__ import annotations

import base64
import json
import urllib.request
import uuid
from typing import Any

from app.downloader.base import BaseDownloader, DownloaderError


class Aria2Client(BaseDownloader):
    kind = "aria2"

    def __init__(self, base_url: str, secret: str = "", timeout: int = 15):
        raw = (base_url or "").strip().rstrip("/")
        if raw and not raw.endswith("/jsonrpc"):
            raw = f"{raw}/jsonrpc"
        self.rpc_url = raw
        self.secret = (secret or "").strip()
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _rpc(self, method: str, params: list[Any] | None = None) -> Any:
        if not self.rpc_url:
            raise DownloaderError("未配置 ARIA2 RPC 地址，请前往系统设置填写")
        call_params: list[Any] = []
        if self.secret:
            call_params.append(f"token:{self.secret}")
        if params:
            call_params.extend(params)
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex[:8],
            "method": method,
            "params": call_params,
        }).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as e:
            raise DownloaderError(f"连接 ARIA2 失败: {e}")
        if "error" in data:
            err = data["error"]
            raise DownloaderError(f"ARIA2 RPC 错误: {err.get('message') or err}")
        return data.get("result")

    def test(self) -> dict[str, Any]:
        res = self._rpc("aria2.getVersion") or {}
        ver = str(res.get("version") or "UNKNOWN")
        return {"ok": True, "version": ver, "message": f"ARIA2 {ver} 连通正常"}

    def add_torrent(
        self,
        *,
        urls: str = "",
        torrent_bytes: bytes | None = None,
        save_path: str = "",
        category: str = "",
        tags: str = "",
    ) -> str:
        opts: dict[str, str] = {}
        if save_path:
            opts["dir"] = save_path
        if torrent_bytes:
            b64 = base64.b64encode(torrent_bytes).decode("ascii")
            gid = self._rpc("aria2.addTorrent", [b64, [], opts])
            return str(gid or "Ok.")
        if urls:
            gid = self._rpc("aria2.addUri", [[urls], opts])
            return str(gid or "Ok.")
        raise DownloaderError("缺少有效种子或磁力链接")

    def list_torrents(
        self,
        *,
        tag: str = "",
        hashes: str = "",
        category: str = "",
        save_path: str = "",
    ) -> list[dict[str, Any]]:
        fields = ["gid", "status", "totalLength", "completedLength", "dir", "infoHash", "files", "followedBy"]
        rows: list[dict[str, Any]] = []
        for method, extra in (
            ("aria2.tellActive", [fields]),
            ("aria2.tellWaiting", [0, 50, fields]),
            ("aria2.tellStopped", [0, 50, fields]),
        ):
            try:
                part = self._rpc(method, extra)
                if isinstance(part, list):
                    rows.extend(part)
            except Exception:
                pass

        by_gid = {str(r.get("gid") or "").lower(): r for r in rows if r.get("gid")}

        want_hashes = {h.strip().lower() for h in hashes.split("|") if h.strip()}
        want_sp = save_path.rstrip("/") if save_path else ""
        # Aria2 has no native tag field; avoid returning unrelated tasks when caller queries strictly by tag
        if tag and not want_hashes and not want_sp:
            return []

        out: list[dict[str, Any]] = []
        for orig in rows:
            r = orig
            resolved = True
            seen: set[str] = set()
            while True:
                cur_gid = str(r.get("gid") or "").lower()
                if cur_gid:
                    if cur_gid in seen:
                        resolved = False
                        break
                    seen.add(cur_gid)
                followed = r.get("followedBy") or []
                if isinstance(followed, str):
                    followed = [followed]
                if not followed:
                    break
                child_gid = str(followed[0] or "").lower()
                child = by_gid.get(child_gid)
                if child is None:
                    # Magnet metadata finished but its followedBy child torrent is not visible yet;
                    # do NOT treat metadata completion as the real download completion.
                    resolved = False
                    break
                r = child

            orig_ih = str(orig.get("infoHash") or "").lower()
            orig_gid = str(orig.get("gid") or "").lower()
            ih = str(r.get("infoHash") or orig_ih or "").lower()
            gid = str(r.get("gid") or orig_gid or "").lower()
            ddir = str(r.get("dir") or orig.get("dir") or "")
            if want_hashes and ih not in want_hashes and orig_gid not in want_hashes and gid not in want_hashes:
                continue
            if want_sp and ddir.rstrip("/") != want_sp:
                continue

            if not resolved:
                out.append({
                    "hash": orig_ih or orig_gid,
                    "gid": orig_gid,
                    "progress": 0.0,
                    "size": 0,
                    "save_path": ddir,
                    "content_path": ddir,
                    "state": "downloading",
                    "done": False,
                    "followed_by_pending": True,
                })
                continue

            total = int(r.get("totalLength") or 0)
            comp = int(r.get("completedLength") or 0)
            prog = (comp / total) if total > 0 else (1.0 if r.get("status") == "complete" else 0.0)
            st = str(r.get("status") or "")
            done = st == "complete" or (total > 0 and prog >= 0.9999)
            out.append({
                "hash": ih or gid,
                "gid": gid,
                "progress": min(1.0, prog),
                "size": total,
                "save_path": ddir,
                "content_path": ddir,
                "state": "uploading" if done else "downloading",
                "done": done,
            })
        return out

    def delete_torrents(self, hashes: str, delete_files: bool = False) -> None:
        want = {h.strip().lower() for h in hashes.split("|") if h.strip()}
        if not want:
            return
        # Resolve infoHash -> GID if needed because Aria2 RPC remove methods require GID
        gids: set[str] = set()
        for item in self.list_torrents(hashes=hashes):
            if item.get("gid"):
                gids.add(str(item["gid"]))
        for h in want:
            if len(h) == 16:
                gids.add(h)
        for gid in gids:
            try:
                self._rpc("aria2.forceRemove", [gid])
            except Exception:
                pass
            try:
                self._rpc("aria2.removeDownloadResult", [gid])
            except Exception:
                pass

    def pause_torrents(self, hashes: str) -> None:
        for raw in hashes.replace(",", "|").split("|"):
            gid = raw.strip()
            if gid:
                self._rpc("aria2.pause", [gid])
