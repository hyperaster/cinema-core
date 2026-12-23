# -*- coding: utf-8 -*-
"""Unified video/subtitle scanner and episode number extractor for movie, TV, and anime."""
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

# Ordered from most specific to most general
_EPISODE_PATTERNS = [
    re.compile(r"S(?P<season>\d{1,2})\s*E(?P<ep>\d{1,4})(?!\d)", re.I),
    re.compile(r"\b(?P<season>\d{1,2})x(?P<ep>\d{1,4})\b", re.I),
    re.compile(r"第\s*(?P<ep>\d{1,4})\s*[话話集回]"),
    re.compile(r"\bEP\.?\s*(?P<ep>\d{1,4})(?:v\d)?\b", re.I),
    re.compile(r"[\[\(【]\s*(?P<ep>\d{1,3})(?:v\d)?(?:\s*END|\s*完)?\s*[\]\)】]", re.I),
    re.compile(r"[\s\-_]+(?P<ep>\d{1,3})(?:v\d)?(?:[\s\-_\[\(\.]|$)"),
]

_OVA_RE = re.compile(r"(^|[\s._\-\[\(])(OVA|OAD|SP|Special)\s*(?P<ep>\d{1,3})?([\s._\-\]\)]|$)", re.I)

_SUB_LANG_PATTERNS = [
    (re.compile(r"\.(sc|chs|zh-?hans|gb|简|简体)\b", re.I), "sc"),
    (re.compile(r"\.(tc|cht|zh-?hant|big5|繁|繁体)\b", re.I), "tc"),
    (re.compile(r"\.(zh|chi|cn)\b", re.I), "zh"),
    (re.compile(r"\.(jp|jpn|ja)\b", re.I), "jpn"),
    (re.compile(r"\.(en|eng)\b", re.I), "eng"),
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


def extract_season_episode(filename: str, *, default_season: int = 1, episode_offset: int = 0) -> tuple[int, int | None, bool]:
    """Extract (season, episode, is_ova) from a media filename."""
    stem = os.path.splitext(os.path.basename(filename))[0]
    # Remove common technical tokens (resolution, codecs, crc32, years) to avoid false episode matches
    cleaned = re.sub(r"\[[0-9A-Fa-f]{8}\]", " ", stem)
    cleaned = re.sub(r"\b(2160p|1080p|1080i|720p|480p|4K|x264|x265|H\.?264|H\.?265|HEVC|AVC|AV1|10bit|8bit|AAC|FLAC|DTS|DDP5\.1|HDR10)\b", " ", cleaned, flags=re.I)
    cleaned = re.sub(r"\b(19\d{2}|20\d{2})\b", " ", cleaned)

    ova_m = _OVA_RE.search(cleaned)
    is_ova = bool(ova_m)

    for pat in _EPISODE_PATTERNS:
        m = pat.search(cleaned)
        if m:
            gd = m.groupdict()
            s = int(gd["season"]) if gd.get("season") else default_season
            ep = int(gd["ep"]) + int(episode_offset)
            if ep >= 0:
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
