# -*- coding: utf-8 -*-
"""Torrent title metadata enrichment and scoring (resolution, codec, subgroup, pack)."""
from __future__ import annotations

import re
from typing import Iterable

from app.indexers.base import TorrentResult

_RES_PATTERNS = [
    (re.compile(r"\b(2160p|4K|UHD)\b", re.I), "2160P"),
    (re.compile(r"\b(1080p|1080i|FHD)\b", re.I), "1080P"),
    (re.compile(r"\b(720p|HD)\b", re.I), "720P"),
    (re.compile(r"\b(480p|SD)\b", re.I), "480P"),
]
_CODEC_PATTERNS = [
    (re.compile(r"\b(AV1)\b", re.I), "AV1"),
    (re.compile(r"\b(HEVC|H\.?265|x265)\b", re.I), "HEVC"),
    (re.compile(r"\b(AVC|H\.?264|x264)\b", re.I), "H264"),
]
_SUBGROUP_RE = re.compile(r"^\s*(?:\[([^\]\[\r\n]{1,40})\]|【([^】\r\n]{1,40})】)")
_PACK_RE = re.compile(
    r"(合集|全集|全\d+[集话]|Complete|Season\s*\d+|S\d{1,2}\s*-\s*S?\d{1,2}|\b0?1\s*[-~]\s*\d{2}\b|BDRip.*Box|BD-?BOX)",
    re.I,
)
_HASH_MAGNET_RE = re.compile(r"btih:([A-Fa-f0-9]{40}|[A-Z2-7]{32})", re.I)


def enrich_result(item: TorrentResult, *, prefer_pack: bool = False) -> TorrentResult:
    t = item.title or ""
    if not item.resolution:
        for pat, label in _RES_PATTERNS:
            if pat.search(t):
                item.resolution = label
                break
    if not item.codec:
        for pat, label in _CODEC_PATTERNS:
            if pat.search(t):
                item.codec = label
                break
    if not item.subgroup:
        m = _SUBGROUP_RE.match(t)
        if m:
            item.subgroup = (m.group(1) or m.group(2) or "").strip()
    if not item.is_pack and _PACK_RE.search(t):
        item.is_pack = True
    if not item.info_hash and item.magnet_url:
        hm = _HASH_MAGNET_RE.search(item.magnet_url)
        if hm:
            item.info_hash = hm.group(1).lower()

    # Heuristic relevance score
    score = 0
    if item.resolution == "2160P":
        score += 30
    elif item.resolution == "1080P":
        score += 25
    elif item.resolution == "720P":
        score += 10
    if item.codec in ("HEVC", "AV1"):
        score += 6
    score += min(item.seeders, 100) // 2
    if prefer_pack and item.is_pack:
        score += 40
    item.score = score
    return item


def filter_and_sort_results(
    items: Iterable[TorrentResult],
    *,
    exclude_keywords: list[str] | None = None,
    prefer_pack: bool = False,
) -> list[TorrentResult]:
    excludes = [k.strip() for k in (exclude_keywords or []) if k and k.strip()]
    out: list[TorrentResult] = []
    seen: set[str] = set()
    for raw in items:
        item = enrich_result(raw, prefer_pack=prefer_pack)
        if excludes and any(
            re.search(re.escape(kw), item.title, re.I) for kw in excludes
        ):
            continue
        dedup_key = (
            item.info_hash.lower()
            if item.info_hash
            else f"{item.indexer_id}:{item.download_url or item.magnet_url or item.title}"
        )
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        out.append(item)
    out.sort(key=lambda r: (r.score, r.seeders, r.published_at), reverse=True)
    return out
