# -*- coding: utf-8 -*-
"""Torrent title metadata enrichment, activity/relevance sorting, episode/pack parsing, and subgroup grouping."""
from __future__ import annotations

import html as _html
import re
from typing import Any, Iterable

from app.indexers.base import TorrentResult
from app.organizer.parser import detect_pack_info, extract_season_episode

# Explicit pixel heights checked BEFORE loose keywords (so '1080p.UHD.BluRay' -> 1080P, not 2160P).
# Supports glued prefixes like BD1080P / WEB1080P / HD720P as well as _1080p_ / [1080p].
_RES_PATTERNS = [
    (re.compile(r"(?<![A-Za-z0-9])(?:BD|WEB|HD|TV|UHD)?(2160p|3840[x×]2160)(?![A-Za-z0-9])", re.I), "2160P"),
    (re.compile(r"(?<![A-Za-z0-9])(?:BD|WEB|HD|TV)?(1080p|1080i|1920[x×]1080)(?![A-Za-z0-9])", re.I), "1080P"),
    (re.compile(r"(?<![A-Za-z0-9])(?:BD|WEB|HD|TV)?(720p|1280[x×]720)(?![A-Za-z0-9])", re.I), "720P"),
    (re.compile(r"(?<![A-Za-z0-9])(?:BD|WEB|HD|TV)?(480p|576p|848[x×]480)(?![A-Za-z0-9])", re.I), "480P"),
    (re.compile(r"(?<![A-Za-z0-9])(4K|UHD)(?![A-Za-z0-9])", re.I), "2160P"),
    (re.compile(r"(?<![A-Za-z0-9])(FHD)(?![A-Za-z0-9])", re.I), "1080P"),
]
_SOURCE_RES_FALLBACK = [
    (re.compile(r"(?<![A-Za-z0-9])(BDMV|BD[\s.-]?Remux|REMUX)(?![A-Za-z0-9])", re.I), "1080P"),
    (re.compile(r"(?<![A-Za-z0-9])(Blu-?Ray|BDRip|WEB-?DL|WEBRip)(?![A-Za-z0-9])", re.I), "HD"),
    (re.compile(r"(?<![A-Za-z0-9])(DVDRip|HDTV)(?![A-Za-z0-9])", re.I), "SD"),
]
_CODEC_PATTERNS = [
    (re.compile(r"(?<![A-Za-z0-9])(AV1)(?![A-Za-z0-9])", re.I), "AV1"),
    (re.compile(r"(?<![A-Za-z0-9])(HEVC|H[\s.]?265|x265)(?![A-Za-z0-9])", re.I), "HEVC"),
    (re.compile(r"(?<![A-Za-z0-9])(AVC|H[\s.]?264|x264)(?![A-Za-z0-9])", re.I), "H264"),
]
_SUBGROUP_RE = re.compile(r"^\s*(?:\[([^\]\[\r\n]{1,42})\]|【([^】\r\n]{1,42})】)")
_TRAILING_TRACKER_RE = re.compile(r"(?:\s*\[(?:TGx|rartv|eztv|eztvx|ettv|mkvcage|yts(?:\.mx|\.lt)?|yify|rarbg|1337x)\])+\s*$", re.I)
_RELEASE_SUFFIX_RE = re.compile(r"(?<!\bCHS)(?<!\bCHT)(?<!\bWEB)(?<!\bDTS)(?<!\bHDR)(?<!\bBlu)(?<!\bBD)(?<!\b10)(?<!\b8)-\s*([A-Za-z0-9][A-Za-z0-9_.&]{1,20})(?:\.(?:mkv|mp4|avi|ts))?$", re.I)
_KNOWN_BRACKET_GROUP_RE = re.compile(r"\[(YTS[\s.]MX|YIFY|RARBG|TGx)\]", re.I)
_BAD_SUBGROUP_RE = re.compile(
    r"^(?:"
    r"1080p|2160p|720p|480p|4K|UHD|FHD|HD|SD|HEVC|AVC|AV1|x265|x264|H[\s.]?264|H[\s.]?265|10-?bit|8-?bit|"
    r"BD|BDRip|BDMV|BDRemux|Remux|Blu-?Ray|WebRip|WEB-?DL|WEB|DVDRip|HDTV|RAW|MP4|MKV|AVI|TS|"
    r"AAC|FLAC|AC3|DTS|DDP?|Atmos|TrueHD|HDR|HDR10\+?|DV|DoVi|IMAX|PROPER|REPACK|EXTENDED|UNRATED|"
    r"NEW|\d+月新番|アニメ|动画|番剧|剧场版|合集|全集|无修|无修版|TV版.*|简体|繁体|双语|中字|国语|粤语|"
    r"ENG|CHS|CHT|SC|TC|JPN|JP|KOR|CHI|ZH|CN|EN|MULTI|DUAL|SUB|SUBS|VOSTFR|"
    r"NOGRP|NOGROUP|ANON|UNKNOWN|DAILY|COM|NET|ORG"
    r")$",
    re.I,
)
_SEASON_PACK_HINT_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:BDRip|BDMV|Season\s*\d+|S\d{1,2}|Complete|Batch|Collection)(?![A-Za-z0-9])|"
    r"(?:第[一二三四五六七八九十\d]+[季期部])",
    re.I,
)
_HASH_MAGNET_RE = re.compile(r"btih:([A-Fa-f0-9]{40}|[A-Z2-7]{32})", re.I)
_ASCII_ALNUM_RE = re.compile(r"^[A-Za-z0-9]+$")
_STALE_DHT_MARKERS = ("solidtorrents", "bitsearch", "torrents-csv", "btdig")


def _is_stale_dht_indexer_name(indexer_name: str) -> bool:
    low = (indexer_name or "").lower()
    return any(k in low for k in _STALE_DHT_MARKERS)


def _has_public_trackers(item: TorrentResult) -> bool:
    mag = (item.magnet_url or "").lower()
    return item.download_url.lower().startswith("magnet:") or "tr=" in mag


def _compile_exclude_patterns(exclude_keywords: list[str] | None) -> list[re.Pattern[str]]:
    """Compile exclude keywords with token-boundary guards for short ASCII words (e.g. TS/TC/HC/CAM)
    so release tags never false-match inside words like 'Shitsumon', 'DTS', 'Watch', or 'Yuru Camp'."""
    pats: list[re.Pattern[str]] = []
    for raw in exclude_keywords or []:
        kw = (raw or "").strip()
        if not kw:
            continue
        esc = re.escape(kw)
        if _ASCII_ALNUM_RE.match(kw):
            pats.append(re.compile(rf"(?<![A-Za-z0-9]){esc}(?![A-Za-z0-9])", re.I))
        else:
            pats.append(re.compile(esc, re.I))
    return pats


def _unescape_html_entities(text: str, rounds: int = 3) -> str:
    """Decode one or more layers of HTML entities left behind by RSS feeds/trackers."""
    s = text or ""
    for _ in range(max(1, rounds)):
        decoded = _html.unescape(s)
        if decoded == s:
            break
        s = decoded
    return s


def _repair_mojibake(text: str) -> str:
    """Repair common UTF-8-decoded-as-Latin1 mojibake in tracker RSS titles (e.g. 'Ã§Â»Â ...' -> '绝命毒师')."""
    s = _unescape_html_entities(text or "")
    if any(ch in s for ch in ("Ã", "å", "æ", "ç", "é", "è")):
        try:
            fixed = s.encode("latin1").decode("utf-8")
            if fixed and fixed != s:
                return _unescape_html_entities(fixed)
        except Exception:
            pass
    return s


def extract_subgroup_name(title: str) -> str:
    t = _unescape_html_entities(_repair_mojibake(title)).strip()
    m = _SUBGROUP_RE.match(t)
    if m:
        cand = (m.group(1) or m.group(2) or "").strip()
        if cand and not _BAD_SUBGROUP_RE.match(cand) and not cand.isdigit():
            return cand
        rest = t[m.end():].lstrip()
        m2 = _SUBGROUP_RE.match(rest)
        if m2:
            cand2 = (m2.group(1) or m2.group(2) or "").strip()
            if cand2 and not _BAD_SUBGROUP_RE.match(cand2) and not cand2.isdigit():
                return cand2
    # Strip trailing tracker/site badges (e.g. [TGx], [rartv]) before matching scene '-GROUP' suffix
    t_clean = _TRAILING_TRACKER_RE.sub("", t).strip()
    m_end = _RELEASE_SUFFIX_RE.search(t_clean)
    if m_end:
        cand = m_end.group(1).strip()
        # Reject domain suffixes like 'daily.com', pure digits, and tech/language tokens
        if (
            cand
            and "." not in cand
            and not _BAD_SUBGROUP_RE.match(cand)
            and not cand.isdigit()
        ):
            return cand
    m_known = _KNOWN_BRACKET_GROUP_RE.search(t)
    if m_known:
        return m_known.group(1).replace(" ", ".").upper()
    return ""


def enrich_result(
    item: TorrentResult,
    *,
    prefer_pack: bool = False,
    default_season: int = 1,
    media_type: str = "",
) -> TorrentResult:
    t = _repair_mojibake(item.title or "")
    item.title = t
    if not item.resolution:
        for pat, label in _RES_PATTERNS:
            if pat.search(t):
                item.resolution = label
                break
        if not item.resolution:
            for pat, label in _SOURCE_RES_FALLBACK:
                if pat.search(t):
                    item.resolution = label
                    break
    if not item.codec:
        for pat, label in _CODEC_PATTERNS:
            if pat.search(t):
                item.codec = label
                break
    if item.subgroup:
        sg_clean = _repair_mojibake(item.subgroup).strip()
        item.subgroup = "" if _BAD_SUBGROUP_RE.match(sg_clean) else sg_clean
    if not item.subgroup:
        item.subgroup = extract_subgroup_name(t)
    if not item.info_hash and item.magnet_url:
        hm = _HASH_MAGNET_RE.search(item.magnet_url)
        if hm:
            item.info_hash = hm.group(1).lower()

    is_pack, _pack_label = detect_pack_info(t)
    if is_pack:
        item.is_pack = True

    s_num, ep_num, is_ova = extract_season_episode(t, default_season=default_season, ignore_packs=True)
    item.season = s_num
    item.is_ova = is_ova

    # For TV/Anime: large un-numbered releases with season/BD hints (e.g. 3.5GB S2 pack) are packs, not single eps
    if media_type in ("anime", "tv") and not item.is_pack and ep_num is None and not is_ova:
        if item.size_bytes >= 2_400_000_000 or (item.size_bytes >= 1_500_000_000 and _SEASON_PACK_HINT_RE.search(t)):
            item.is_pack = True

    # Packs must NEVER carry a single episode number
    item.episode = None if item.is_pack else ep_num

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
    media_type: str = "",
    sort_by_activity: bool = False,
    live_scrape_unavailable: bool = False,
) -> list[TorrentResult]:
    exclude_pats = _compile_exclude_patterns(exclude_keywords)
    out: list[TorrentResult] = []
    seen: set[str] = set()
    for raw in items:
        item = enrich_result(
            raw,
            prefer_pack=prefer_pack,
            default_season=default_season,
            media_type=media_type,
        )
        if exclude_pats and any(p.search(item.title) for p in exclude_pats):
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

    if sort_by_activity:
        # Movies: live-verified first, then torrent activity, resolution quality, freshness.
        res_rank = {"2160P": 4, "1080P": 3, "720P": 2, "HD": 2, "480P": 1, "SD": 1}

        def _activity_key(r: TorrentResult) -> tuple[int, int, int, int, int, int, int]:
            if live_scrape_unavailable:
                prefer_non_stale = 0 if _is_stale_dht_indexer_name(r.indexer_name) else 1
                prefer_tracker = 1 if _has_public_trackers(r) else 0
            else:
                prefer_non_stale = 1
                prefer_tracker = 1
            return (
                1 if r.live_verified else 0,
                int(r.seeders or 0),
                int(r.leechers or 0),
                prefer_non_stale,
                prefer_tracker,
                res_rank.get(r.resolution, 0),
                int(r.published_at or 0),
            )

        out.sort(key=_activity_key, reverse=True)
    else:
        out.sort(key=lambda r: (r.score, r.seeders, r.published_at), reverse=True)
    return out


def group_results_by_subgroup(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group torrent results by subgroup/release group, sorting episodes and packs cleanly inside each group."""
    buckets: dict[str, dict[str, Any]] = {}
    for r_orig in results:
        r = dict(r_orig)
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
        if r.get("is_pack"):
            _, plabel = detect_pack_info(str(r.get("title") or ""))
            r["pack_label"] = f"合集 {plabel}" if plabel and plabel != "合集" and not plabel.startswith("全") else (plabel or "合集")
            b["pack_count"] += 1
        b["items"].append(r)
        ep = r.get("episode")
        if not r.get("is_pack") and isinstance(ep, int) and ep > 0:
            b["episode_numbers"].add(ep)
        b["max_seeders"] = max(b["max_seeders"], int(r.get("seeders") or 0))
        if r.get("resolution"):
            b["resolutions"].add(str(r["resolution"]))
        if r.get("indexer_name"):
            b["indexers"].add(str(r["indexer_name"]))

    groups: list[dict[str, Any]] = []
    for key, b in buckets.items():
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
        pack_kept: dict[str, dict[str, Any]] = {}
        other_kept = 0
        for it in items_raw:
            is_pack = bool(it.get("is_pack"))
            ep = it.get("episode")
            if is_pack:
                pk = str(it.get("pack_label") or "合集")
                if pk in pack_kept:
                    existing = pack_kept[pk]
                    if int(existing.get("size_bytes") or 0) < 1024 * 1024 and int(it.get("size_bytes") or 0) >= 1024 * 1024:
                        existing["size_bytes"] = it["size_bytes"]
                    if not existing.get("resolution") and it.get("resolution"):
                        existing["resolution"] = it["resolution"]
                    existing["seeders"] = max(int(existing.get("seeders") or 0), int(it.get("seeders") or 0))
                    continue
                if len(pack_kept) >= 4:
                    continue
                pack_kept[pk] = it
                deduped.append(it)
            elif isinstance(ep, int) and ep > 0:
                ep_key = (bool(it.get("is_ova")), ep)
                existing = ep_kept.get(ep_key)
                if existing is not None:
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
                if other_kept >= 3:
                    continue
                other_kept += 1
                deduped.append(it)

        deduped.sort(
            key=lambda x: (
                0 if (isinstance(x.get("episode"), int) and x["episode"] > 0 and not x.get("is_pack")) else (1 if x.get("is_pack") else 2),
                int(x["episode"]) if (isinstance(x.get("episode"), int) and not x.get("is_pack")) else 99999,
                -int(x.get("score") or 0),
                -int(x.get("seeders") or 0),
            )
        )
        neg_offsets = [int(x.get("episode_offset") or 0) for x in deduped if int(x.get("episode_offset") or 0) != 0]
        grp_offset = max(set(neg_offsets), key=neg_offsets.count) if neg_offsets else 0
        groups.append({
            "subgroup": b["subgroup"],
            "label": b["label"],
            "is_named": key != "__other__",
            "count": len(deduped),
            "episode_count": len(b["episode_numbers"]),
            "pack_count": len(pack_kept),
            "max_seeders": b["max_seeders"],
            "resolutions": sorted(b["resolutions"], reverse=True),
            "indexers": sorted(b["indexers"]),
            "rss_url": "",
            "episode_offset": grp_offset,
            "items": deduped,
        })

    groups.sort(
        key=lambda g: (
            1 if g["is_named"] else 0,
            g["episode_count"],
            g["pack_count"],
            g["count"],
            g["max_seeders"],
        ),
        reverse=True,
    )
    return groups
