# -*- coding: utf-8 -*-
"""Unified video/subtitle scanner, pack range detector, and episode number extractor."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

VIDEO_EXTS = frozenset({".mkv", ".mp4", ".avi", ".ts", ".m2ts", ".mov", ".webm", ".wmv", ".flv"})
SUBTITLE_EXTS = frozenset({".ass", ".ssa", ".srt", ".vtt", ".sup", ".sub"})

_JUNK_RE = re.compile(
    r"(^|[\s._\-\[\(])(sample|trailer|preview|ncop\d*|nced\d*|cm\d*|pv\d*|menu\d*|creditless|teaser|extra|bonus)([\s._\-\]\)]|$)",
    re.I,
)

# Multi-episode range patterns (must be detected BEFORE single-episode patterns so packs are never labeled E04/E12)
_RANGE_PATTERNS = [
    re.compile(r"S\d{1,2}\s*E(?P<start>\d{1,3})\s*[-~～—–]\s*E?(?P<end>\d{1,3})(?![0-9])", re.I),
    re.compile(r"第\s*(?P<start>\d{1,3})\s*[-~～—–]\s*(?P<end>\d{1,3})\s*[话話集回]"),
    re.compile(r"(?<![A-Za-z0-9])EP?\.?\s*(?P<start>\d{1,3})\s*[-~～—–]\s*E?P?\.?(?P<end>\d{1,3})(?![A-Za-z0-9])", re.I),
    re.compile(r"[\[\(【]\s*(?:BD\s*|WEB\s*|TV\s*)?(?P<start>\d{1,3})\s*[-~～—–]\s*(?P<end>\d{1,3})(?:\s*(?:END|Fin|完|\+.*))?\s*[\]\)】]", re.I),
    re.compile(r"(?:^|[\s_])(?P<start>0?\d{1,2})[-~～—–](?P<end>\d{1,3})(?:\s*(?:END|Fin|完))?(?=$|[\s_\[\(（【\.])", re.I),
]

_PACK_KEYWORD_RE = re.compile(
    r"(合集|全集|全\s*\d+\s*[集话話回]|全[一二三四五六七八九十]+[集话話]|"
    r"(?<![A-Za-z])(?:Complete|Batch|Collection|BD-?BOX|DVD-?BOX)(?![A-Za-z])|"
    r"S\d{1,2}\s*[-~～]\s*S\d{1,2}|"
    r"Vol\.?\s*\d+\s*[-~～]\s*\d+|"
    r"Season\s*\d+\s*[-~～]\s*Season\s*\d+|"
    r"\b(?:0?1|\d{2})\s*\+\s*(?:OVA|OAD|SP|剧场版|特別篇|特别篇))",
    re.I,
)

# Ordered from most specific to most general
_EPISODE_PATTERNS = [
    re.compile(r"S(?P<season>\d{1,2})\s*E(?P<ep>\d{1,4})(?!\d)", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?P<season>\d{1,2})x(?P<ep>\d{1,4})(?![A-Za-z0-9])", re.I),
    re.compile(r"第\s*(?P<ep>\d{1,4})\s*[话話集回]"),
    re.compile(r"(?<![A-Za-z0-9])EP\.?\s*(?P<ep>\d{1,4})(?:v\d)?(?![A-Za-z0-9])", re.I),
    re.compile(r"[\[\(【]\s*(?P<ep>\d{1,3})(?:v\d)?(?:\s*END|\s*Fin|\s*完)?\s*[\]\)】]", re.I),
    re.compile(r"(?:^|[\s\-_])-\s*(?P<ep>\d{1,3})(?:v\d)?(?:\s*END|\s*Fin|\s*完)?(?=$|[\s\-_\[\(（【\.])", re.I),
    re.compile(r"[\s_]+(?P<ep>\d{2,3})(?:v\d)?(?:\s*END|\s*Fin|\s*完)?(?=$|[\s\-_\[\(（【\.])", re.I),
]

_OVA_RE = re.compile(r"(^|[\s._\-\[\(【])(OVA|OAD|SP|Special)\s*(?P<ep>\d{1,3})?([\s._\-\]\)】]|$)", re.I)

_SUB_LANG_PATTERNS = [
    (re.compile(r"\.(sc|chs|zh-?hans|gb|简|简体)\b", re.I), "sc"),
    (re.compile(r"\.(tc|cht|zh-?hant|big5|繁|繁体)\b", re.I), "tc"),
    (re.compile(r"\.(zh|chi|cn)\b", re.I), "zh"),
    (re.compile(r"\.(jp|jpn|ja)\b", re.I), "jpn"),
    (re.compile(r"\.(en|eng)\b", re.I), "eng"),
]

# Pre-cleaning patterns that remove technical/season/year numbers so they are NEVER misread as episode numbers
_NOISE_PATTERNS = [
    re.compile(r"\[[0-9A-Fa-f]{8}\]"),
    re.compile(r"(?<![A-Za-z0-9])(?:3840[x×]2160|1920[x×]1080|1280[x×]720|2160p|1080p|1080i|720p|480p|4K|UHD|FHD)(?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?:x264|x265|H\.?264|H\.?265|HEVC|AVC|AV1|Ma10p|Hi10p|10bit|8bit|MP4|MKV|FLAC|AAC2?\.?0?|AC3|DTS|DDP?5\.1|DDP?2\.0|5\.1|7\.1|2\.0|2\.1|6CH|2CH|60fps|30fps|24fps|HDR10\+?|HDR|BIG5|GB)(?![A-Za-z0-9])", re.I),
    re.compile(r"\d{1,2}月新番"),
    re.compile(r"(?<![A-Za-z0-9])(?:Season\s*\d{1,2}|S\d{1,2}(?!\s*E\d)|\d{1,2}(?:st|nd|rd|th)\s*(?:Season|Cour|Part)|Part\s*\d{1,2}|Cour\s*\d{1,2}|Vol\.?\s*\d{1,2})(?![A-Za-z0-9])", re.I),
    re.compile(r"第\s*[一二三四五六七八九十\d]{1,2}\s*[季期部]"),
    re.compile(r"(?<![0-9])(?:19\d{2}|20\d{2})(?![0-9])"),
]


@dataclass
class ParsedMediaFile:
    abs_path: str
    rel_path: str
    ext: str
    size_bytes: int
    is_subtitle: bool = False
    lang_tag: str = ""
    season: int | None = None
    episode: int | None = None
    is_ova: bool = False


def _strip_noise(text: str) -> str:
    cleaned = text
    for pat in _NOISE_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    return cleaned


def detect_pack_info(title: str) -> tuple[bool, str]:
    """Detect whether a torrent/release title is a multi-episode pack and extract a readable range label."""
    raw = (title or "").strip()
    if not raw:
        return False, ""
    cleaned = _strip_noise(raw)
    for pat in _RANGE_PATTERNS:
        m = pat.search(cleaned)
        if m:
            s_val = int(m.group("start"))
            e_val = int(m.group("end"))
            # Guard against reversed or implausible ranges (like years or codec numbers)
            if 0 <= s_val < e_val <= 999 and (e_val - s_val) >= 1:
                return True, f"{s_val:02d}-{e_val:02d}"
    if _PACK_KEYWORD_RE.search(raw):
        m_full = re.search(r"全\s*(\d{1,3})\s*[集话話回]", raw)
        if m_full:
            return True, f"全{m_full.group(1)}集"
        return True, "合集"
    return False, ""


def extract_season_episode(
    filename: str,
    *,
    default_season: int = 1,
    episode_offset: int = 0,
    ignore_packs: bool = True,
) -> tuple[int, int | None, bool]:
    """Extract (season, episode, is_ova) from a media filename or torrent title."""
    base = os.path.basename(filename)
    stem, ext = os.path.splitext(base)
    # Only strip extension if it is actually a known media/subtitle/torrent extension
    if ext.lower() not in VIDEO_EXTS and ext.lower() not in SUBTITLE_EXTS and ext.lower() != ".torrent":
        stem = base

    # Check explicit SxxExx before noise stripping so S02E05 preserves season=2
    m_se = re.search(r"S(?P<season>\d{1,2})\s*E(?P<ep>\d{1,4})(?!\d)", stem, re.I)
    is_pack, _ = detect_pack_info(stem) if ignore_packs else (False, "")
    ova_m = _OVA_RE.search(stem)
    is_ova = bool(ova_m)

    if is_pack:
        # Packs cover multiple episodes and must NEVER carry a single episode number
        s_match = re.search(r"(?<![A-Za-z0-9])(?:S|Season\s*)(?P<s>\d{1,2})(?![A-Za-z0-9])", stem, re.I)
        s = int(s_match.group("s")) if s_match else default_season
        return s, None, is_ova

    if m_se:
        s = int(m_se.group("season"))
        ep = int(m_se.group("ep")) + int(episode_offset)
        if ep >= 0:
            return s, ep, is_ova

    cleaned = _strip_noise(stem)

    for pat in _EPISODE_PATTERNS:
        m = pat.search(cleaned)
        if m:
            gd = m.groupdict()
            s = int(gd["season"]) if gd.get("season") else default_season
            ep = int(gd["ep"]) + int(episode_offset)
            if 0 <= ep <= 2000:
                return s, ep, is_ova

    if ova_m and ova_m.group("ep"):
        return 0, int(ova_m.group("ep")), True
    return default_season, None, is_ova


def extract_subtitle_lang(filename: str) -> str:
    stem = os.path.splitext(os.path.basename(filename))[0]
    for pat, code in _SUB_LANG_PATTERNS:
        if pat.search(stem):
            return code
    return ""


def scan_media_source(
    source_path: str,
    *,
    min_video_mb: int = 40,
    keep_subtitles: bool = True,
    allow_ova_names: bool = False,
) -> tuple[list[ParsedMediaFile], list[ParsedMediaFile]]:
    """Scan a single file or directory and return (videos, subtitles)."""
    videos: list[ParsedMediaFile] = []
    subtitles: list[ParsedMediaFile] = []
    min_bytes = max(1, int(min_video_mb)) * 1024 * 1024

    def _inspect(fpath: str, rel: str) -> None:
        ext = os.path.splitext(fpath)[1].lower()
        base = os.path.basename(fpath)
        try:
            sz = os.path.getsize(fpath)
        except OSError:
            return
        if ext in VIDEO_EXTS:
            if not allow_ova_names and _JUNK_RE.search(base):
                return
            if sz < min_bytes:
                return
            videos.append(ParsedMediaFile(abs_path=fpath, rel_path=rel, ext=ext.lstrip("."), size_bytes=sz))
        elif keep_subtitles and ext in SUBTITLE_EXTS:
            subtitles.append(
                ParsedMediaFile(
                    abs_path=fpath,
                    rel_path=rel,
                    ext=ext.lstrip("."),
                    size_bytes=sz,
                    is_subtitle=True,
                    lang_tag=extract_subtitle_lang(base),
                )
            )

    if os.path.isfile(source_path):
        _inspect(source_path, os.path.basename(source_path))
    elif os.path.isdir(source_path):
        for root, _dirs, files in os.walk(source_path):
            for fn in sorted(files):
                fp = os.path.join(root, fn)
                rel = os.path.relpath(fp, source_path)
                _inspect(fp, rel)

    videos.sort(key=lambda x: x.rel_path)
    subtitles.sort(key=lambda x: x.rel_path)
    return videos, subtitles
