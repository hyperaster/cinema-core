# -*- coding: utf-8 -*-
"""Torrent title metadata enrichment, relevance scoring, episode parsing, and subgroup grouping."""
from __future__ import annotations

import re
from typing import Any, Iterable

from app.indexers.base import TorrentResult
from app.organizer.parser import extract_season_episode

_RES_PATTERNS = [
    (re.compile(r"\b(2160p|4K|UHD|3840[x×]2160)\b", re.I), "2160P"),
    (re.compile(r"\b(1080p|1080i|FHD|1920[x×]1080)\b", re.I), "1080P"),
    (re.compile(r"\b(720p|HD|1280[x×]720)\b", re.I), "720P"),
    (re.compile(r"\b(480p|SD)\b", re.I), "480P"),
]
_CODEC_PATTERNS = [
    (re.compile(r"\b(AV1)\b", re.I), "AV1"),
    (re.compile(r"\b(HEVC|H\.?265|x265)\b", re.I), "HEVC"),
    (re.compile(r"\b(AVC|H\.?264|x264)\b", re.I), "H264"),
]
_SUBGROUP_RE = re.compile(r"^\s*(?:\[([^\]\[\r\n]{1,42})\]|【([^】\r\n]{1,42})】)")
_RELEASE_SUFFIX_RE = re.compile(r"-([A-Za-z0-9]{2,18})(?:\.[A-Za-z0-9]{2,4})?$")
_BAD_SUBGROUP_RE = re.compile(r"^(?:1080p|2160p|720p|480p|4K|HEVC|x265|x264|H\.?264|H\.?265|BD|BDRip|WebRip|WEB-?DL|RAW|MP4|MKV|NEW|\d+月新番)$", re.I)
_PACK_RE = re.compile(
    r"(合集|全集|全\d+[集话話]|Complete|Season\s*\d+|S\d{1,2}\s*-\s*S?\d{1,2}|\b0?1\s*[-~]\s*\d{2}\b|BDRip.*Box|BD-?BOX)",
    re.I,
)
_HASH_MAGNET_RE = re.compile(r"btih:([A-Fa-f0-9]{40}|[A-Z2-7]{32})", re.I)


def extract_subgroup_name(title: str) -> str:
    t = (title or "").strip()
    m = _SUBGROUP_RE.match(t)
    if m:
        cand = (m.group(1) or m.group(2) or "").strip()
        if cand and not _BAD_SUBGROUP_RE.match(cand):
            return cand
        # Some anime titles have [1月新番][字幕组] -> try second bracket
        rest = t[m.end():].lstrip()
        m2 = _SUBGROUP_RE.match(rest)
        if m2:
            cand2 = (m2.group(1) or m2.group(2) or "").strip()
            if cand2 and not _BAD_SUBGROUP_RE.match(cand2):
                return cand2
    # Fallback for western TV/Movie release groups like ...1080p.WEB-DL-FLUX
    m_end = _RELEASE_SUFFIX_RE.search(t)
    if m_end:
        cand = m_end.group(1).strip()
        if cand and not _BAD_SUBGROUP_RE.match(cand) and not cand.isdigit():
            return cand
    return ""


def enrich_result(item: TorrentResult, *, prefer_pack: bool = False, default_season: int = 1) -> TorrentResult:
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
        item.subgroup = extract_subgroup_name(t)
    if not item.is_pack and _PACK_RE.search(t):
        item.is_pack = True
    if not item.info_hash and item.magnet_url:
        hm = _HASH_MAGNET_RE.search(item.magnet_url)
        if hm:
            item.info_hash = hm.group(1).lower()

    s_num, ep_num, is_ova = extract_season_episode(t, default_season=default_season)
    item.season = s_num
    item.episode = ep_num
    item.is_ova = is_ova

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
    default_season: int = 1,
) -> list[TorrentResult]:
    excludes = [k.strip() for k in (exclude_keywords or []) if k and k.strip()]
    out: list[TorrentResult] = []
    seen: set[str] = set()
    for raw in items:
        item = enrich_result(raw, prefer_pack=prefer_pack, default_season=default_season)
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


def group_results_by_subgroup(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group torrent results by subgroup/release group, sorting episodes cleanly inside each group."""
    buckets: dict[str, dict[str, Any]] = {}
    for r in results:
        raw_sg = str(r.get("subgroup") or "").strip()
        key = raw_sg.lower() if raw_sg else "__other__"
        label = raw_sg if raw_sg else "其他 / 未标注字幕组"
        if key not in buckets:
            buckets[key] = {
                "subgroup": raw_sg,
                "label": label,
                "items": [],
                "episode_numbers": set(),
                "pack_count": 0,
                "max_seeders": 0,
                "resolutions": set(),
                "indexers": set(),
            }
        b = buckets[key]
        b["items"].append(r)
        if r.get("is_pack"):
            b["pack_count"] += 1
        ep = r.get("episode")
        if isinstance(ep, int) and ep > 0:
            b["episode_numbers"].add(ep)
        b["max_seeders"] = max(b["max_seeders"], int(r.get("seeders") or 0))
        if r.get("resolution"):
            b["resolutions"].add(str(r["resolution"]))
        if r.get("indexer_name"):
            b["indexers"].add(str(r["indexer_name"]))

    groups: list[dict[str, Any]] = []
    for key, b in buckets.items():
        # Deduplicate repeated episode mirrors/variants inside the same subgroup, merging best size/res/seeders
        items_raw = b["items"]
        items_raw.sort(
            key=lambda x: (
                1 if int(x.get("size_bytes") or 0) >= 1024 * 1024 else 0,
                1 if x.get("resolution") else 0,
                int(x.get("score") or 0),
                1 if any(k in str(x.get("title") or "").lower() for k in ("chs", "sc", "简", "zh-hans")) else 0,
                int(x.get("seeders") or 0),
                int(x.get("published_at") or 0),
            ),
            reverse=True,
        )
        deduped: list[dict[str, Any]] = []
        ep_kept: dict[tuple[bool, int], dict[str, Any]] = {}
        pack_kept = 0
        other_kept = 0
        for it in items_raw:
            is_pack = bool(it.get("is_pack"))
            ep = it.get("episode")
            if is_pack:
                if pack_kept >= 3:
                    continue
                pack_kept += 1
                deduped.append(it)
            elif isinstance(ep, int) and ep > 0:
                ep_key = (bool(it.get("is_ova")), ep)
                existing = ep_kept.get(ep_key)
                if existing is not None:
                    # Merge missing real size/resolution/codec from duplicate mirrors so UI stays complete & uniform
                    if int(existing.get("size_bytes") or 0) < 1024 * 1024 and int(it.get("size_bytes") or 0) >= 1024 * 1024:
                        existing["size_bytes"] = it["size_bytes"]
                    if not existing.get("resolution") and it.get("resolution"):
                        existing["resolution"] = it["resolution"]
                    if not existing.get("codec") and it.get("codec"):
                        existing["codec"] = it["codec"]
                    existing["seeders"] = max(int(existing.get("seeders") or 0), int(it.get("seeders") or 0))
                    continue
                ep_kept[ep_key] = it
                deduped.append(it)
            else:
                if other_kept >= 4:
                    continue
                other_kept += 1
                deduped.append(it)

        deduped.sort(
            key=lambda x: (
                0 if (isinstance(x.get("episode"), int) and x["episode"] > 0 and not x.get("is_pack")) else 1,
                int(x["episode"]) if isinstance(x.get("episode"), int) else 99999,
                -int(x.get("score") or 0),
                -int(x.get("seeders") or 0),
            )
        )
        groups.append({
            "subgroup": b["subgroup"],
            "label": b["label"],
            "is_named": key != "__other__",
            "count": len(deduped),
            "episode_count": len(b["episode_numbers"]),
            "pack_count": pack_kept,
            "max_seeders": b["max_seeders"],
            "resolutions": sorted(b["resolutions"], reverse=True),
            "indexers": sorted(b["indexers"]),
            "rss_url": "",
            "items": deduped,
        })

    # Named subgroups first, then by episode coverage + item count + seeders
    groups.sort(
        key=lambda g: (
            1 if g["is_named"] else 0,
            g["episode_count"],
            g["count"],
            g["max_seeders"],
        ),
        reverse=True,
    )
    return groups
