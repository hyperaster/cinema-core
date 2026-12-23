# -*- coding: utf-8 -*-
"""Downloader factory dispatching across qBittorrent, Transmission, Aria2, and Deluge."""
from __future__ import annotations

from typing import Any

from app.downloader.aria2 import Aria2Client
from app.downloader.base import BaseDownloader, DownloaderError
from app.downloader.deluge import DelugeClient
from app.downloader.qbittorrent import QBittorrentClient
from app.downloader.transmission import TransmissionClient

SUPPORTED_DOWNLOADERS = (
    {"id": "qbittorrent", "name": "qBittorrent"},
    {"id": "transmission", "name": "Transmission"},
    {"id": "aria2", "name": "Aria2"},
    {"id": "deluge", "name": "Deluge"},
)


def create_downloader(settings: dict[str, Any]) -> BaseDownloader:
    kind = str(settings.get("downloader_type") or "qbittorrent").strip().lower()
    url = str(settings.get("qb_url") or "").strip()
    user = str(settings.get("qb_username") or "").strip()
    pwd = str(settings.get("qb_password") or "")
    if kind == "qbittorrent":
        return QBittorrentClient(base_url=url, username=user, password=pwd)
    if kind == "transmission":
        return TransmissionClient(base_url=url, username=user, password=pwd)
    if kind == "aria2":
        return Aria2Client(base_url=url, secret=pwd)
    if kind == "deluge":
        return DelugeClient(base_url=url, password=pwd)
    raise DownloaderError(f"不支持的下载器类型: {kind}")
