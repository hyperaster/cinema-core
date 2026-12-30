# -*- coding: utf-8 -*-
"""Abstract downloader interface and shared path mapping helpers."""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Any


class DownloaderError(RuntimeError):
    pass


class BaseDownloader(ABC):
    """Unified interface for qBittorrent, Transmission, Aria2, and Deluge."""

    kind: str = "generic"

    @abstractmethod
    def test(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def add_torrent(
        self,
        *,
        urls: str = "",
        torrent_bytes: bytes | None = None,
        save_path: str = "",
        category: str = "",
        tags: str = "",
    ) -> str:
        raise NotImplementedError

    @abstractmethod
    def list_torrents(
        self,
        *,
        tag: str = "",
        hashes: str = "",
        category: str = "",
        save_path: str = "",
    ) -> list[dict[str, Any]]:
        """Return normalized list of dicts: {hash, progress (0..1), size, content_path, save_path, state, done}."""
        raise NotImplementedError

    @abstractmethod
    def delete_torrents(self, hashes: str, delete_files: bool = False) -> None:
        raise NotImplementedError

    def pause_torrents(self, hashes: str) -> None:
        return

    def get_files(self, torrent_hash: str) -> list[dict[str, Any]]:
        return []


def map_remote_path_to_local(remote_path: str, remote_root: str, local_root: str) -> str:
    """Translate downloader-reported path into local container filesystem path."""
    rp = (remote_path or "").strip()
    if not rp:
        return ""
    r_root = (remote_root or "").rstrip("/")
    l_root = (local_root or "").rstrip("/")
    if r_root and l_root and r_root != l_root and (rp == r_root or rp.startswith(r_root + "/")):
        return l_root + rp[len(r_root) :]
    return os.path.normpath(rp)
