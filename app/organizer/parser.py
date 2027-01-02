# -*- coding: utf-8 -*-
"""Unified video/subtitle scanner, pack range detector, and episode number extractor."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass

VIDEO_EXTS = frozenset({".mkv", ".mp4", ".avi", ".ts", ".m2ts", ".mov", ".webm", ".wmv", ".flv"})
SUBTITLE_EXTS = frozenset({".ass", ".ssa", ".srt", ".vtt", ".sup", ".sub"})
AUDIO_EXTS = frozenset({".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".alac", ".ape", ".wma"})
SIDE_ASSET_EXTS = frozenset({".cue", ".log", ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".pdf", ".ttf", ".otf", ".ttc", ".nfo", ".txt", ".sfv", ".md5", ".mka"})
INCOMPLETE_DOWNLOAD_EXTS = frozenset({".!qb", ".part", ".aria2", ".crdownload", ".ut", ".bc!", ".tmp"})
_INCOMPLETE_DOWNLOAD_SUFFIXES = tuple(sorted(INCOMPLETE_DOWNLOAD_EXTS)) + (".cinemahub.part",)

MEDIA_ROLE_MAIN = "main"
MEDIA_ROLE_SPECIAL = "special"
MEDIA_ROLE_EXTRA = "extra"
MEDIA_ROLE_THEME_MUSIC = "theme_music"
MEDIA_ROLE_SIDE_ASSET = "side_asset"

_BOUNDARY_L = r"(?:^|[\s._\-\[\(【（])"
_BOUNDARY_R = r"(?:[\s._\-\]\)】）]|$)"

_JUNK_RE = re.compile(
    r"(^|[\s._\-\[\(【（])(sample|trailer|preview|ncop\d*|nced\d*|cm\d*|pv\d*|menu\d*|bdmenu\d*|creditless|textless|teaser|promo|recap|tokuten|extra\d*|bonus\d*)([\s._\-\]\)】）]|$)",
    re.I,
)

_EXTRA_FILENAME_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(rf"{_BOUNDARY_L}(?:ncop\d*|(?:clean|creditless|textless)\s*(?:op|opening)\d*){_BOUNDARY_R}", re.I), "ncop"),
    (re.compile(rf"{_BOUNDARY_L}(?:nced\d*|(?:clean|creditless|textless)\s*(?:ed|ending)\d*){_BOUNDARY_R}", re.I), "nced"),
    (re.compile(rf"{_BOUNDARY_L}(?:creditless|textless){_BOUNDARY_R}", re.I), "tokuten"),
    (re.compile(rf"{_BOUNDARY_L}(?:op\d{{0,2}}(?:v\d)?|opening\d*){_BOUNDARY_R}", re.I), "op"),
    (re.compile(rf"{_BOUNDARY_L}(?:ed\d{{0,2}}(?:v\d)?|ending\d*){_BOUNDARY_R}", re.I), "ed"),
    (re.compile(rf"{_BOUNDARY_L}(?:bd\s*menu\d*|menu\d*){_BOUNDARY_R}", re.I), "menu"),
    (re.compile(rf"{_BOUNDARY_L}(?:pv\d*|web\s*preview\d*|preview\d*|trailer\d*|teaser\d*|promo\d*|spot\d*){_BOUNDARY_R}", re.I), "pv"),
    (re.compile(r"(?:番宣|预告|預告)"), "pv"),
    (re.compile(rf"{_BOUNDARY_L}cm\d*{_BOUNDARY_R}", re.I), "cm"),
    (re.compile(rf"{_BOUNDARY_L}(?:recap|iv\d*|tokuten|sample|extra\d*|bonus\d*){_BOUNDARY_R}", re.I), "tokuten"),
    (re.compile(r"(?:映像特典|音声特典|特典|小剧场|小劇場|访谈|訪談|总集篇|總集篇)"), "tokuten"),
)

_SPECIAL_FILENAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"{_BOUNDARY_L}(?:ova\d*|oad\d*|sp\d*){_BOUNDARY_R}", re.I),
    re.compile(r"[\[\(【（]\s*specials?\s*(?:\d{1,3})?\s*[\]\)】）]", re.I),
    re.compile(rf"{_BOUNDARY_L}specials?\s*\d{{1,3}}{_BOUNDARY_R}", re.I),
    re.compile(r"(?:特别篇|特別篇)\d*"),
)

_EXTRA_DIR_MAP: dict[str, str] = {
    "menu": "menu",
    "menus": "menu",
    "bdmenu": "menu",
    "bd menu": "menu",
    "pv": "pv",
    "pvs": "pv",
    "trailer": "pv",
    "trailers": "pv",
    "teaser": "pv",
    "teasers": "pv",
    "preview": "pv",
    "previews": "pv",
    "番宣": "pv",
    "预告": "pv",
    "預告": "pv",
    "cm": "cm",
    "cms": "cm",
    "ncop": "ncop",
    "nced": "nced",
    "op": "op",
    "ed": "ed",
    "extra": "tokuten",
    "extras": "tokuten",
    "bonus": "tokuten",
    "featurettes": "tokuten",
    "tokuten": "tokuten",
    "特典": "tokuten",
    "映像特典": "tokuten",
    "音声特典": "tokuten",
}
_SPECIAL_DIRS = frozenset({"sp", "sps", "special", "specials", "ova", "oad"})
_THEME_MUSIC_DIRS = frozenset({"cd", "cds", "ost", "music", "theme", "soundtrack", "vocal"})
_SIDE_ASSET_DIRS = frozenset({"scans", "scan", "bk", "booklet", "fonts", "font"})

_THEME_OP_RE = re.compile(rf"{_BOUNDARY_L}(?:op\d{{0,2}}|opening(?:\s*theme)?){_BOUNDARY_R}", re.I)
_THEME_ED_RE = re.compile(rf"{_BOUNDARY_L}(?:ed\d{{0,2}}|ending(?:\s*theme)?){_BOUNDARY_R}", re.I)

# Multi-episode range patterns (must be detected BEFORE single-episode patterns so packs are never labeled E04/E12)
_RANGE_PATTERNS = [
    re.compile(r"S\d{1,2}\s*E(?P<start>\d{1,3})\s*[-~～—–]\s*E?(?P<end>\d{1,3})(?![0-9])", re.I),
    re.compile(r"第\s*(?P<start>\d{1,3})\s*[-~～—–]\s*(?P<end>\d{1,3})\s*[话話集回]"),
    re.compile(r"(?<![A-Za-z0-9])EP?\.?\s*(?P<start>\d{1,3})\s*[-~～—–]\s*E?P?\.?(?P<end>\d{1,3})(?![A-Za-z0-9])", re.I),
    re.compile(r"[\[\(【]\s*(?:BD\s*|WEB\s*|TV\s*)?(?P<start>\d{1,3})\s*[-~～—–]\s*(?P<end>\d{1,3})(?![0-9])[^\]\)】]{0,24}?[\]\)】]", re.I),
    re.compile(r"(?<![0-9])(?P<start>\d{1,3})\s*[-~～—–]\s*(?P<end>\d{1,3})\s*(?:修正|修復|FIX(?:ED)?|v\d+)?\s*(?:合集|全集)", re.I),
    re.compile(r"(?:^|[\s_\.])(?P<start>0?\d{1,2})[-~～—–](?P<end>\d{1,3})(?:\s*(?:END|Fin|完))?(?=$|[\s_\[\(（【\.])", re.I),
]

_PACK_KEYWORD_RE = re.compile(
    r"(合集|全集|全\s*\d+\s*[集话話回]|全[一二三四五六七八九十]+[集话話]|"
    r"(?<![A-Za-z])(?:Complete|Batch|Collection|BD-?BOX|DVD-?BOX|BDMV)(?![A-Za-z])|"
    r"S\d{1,2}\s*[-~～+&]\s*S\d{1,2}|"
    r"S0?1\s+2\s+3|"
    r"Vol\.?\s*\d+\s*[-~～]\s*\d+|"
    r"Season\s*\d+\s*[-~～+&]\s*Season\s*\d+|"
    r"\b(?:0?1|\d{2})\s*\+\s*(?:OVA|OAD|SP|剧场版|特別篇|特别篇))",
    re.I,
)

# Standalone season pack in Western TV releases: 'Show S02 1080p WEB-DL' with NO episode marker
_WESTERN_SEASON_ONLY_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:S\d{1,2}|Season\s*\d{1,2})(?![A-Za-z0-9])",
    re.I,
)
_EXPLICIT_EP_PRESENCE_RE = re.compile(
    r"S\d{1,2}\s*E\d{1,4}|(?<![A-Za-z0-9])\d{1,2}x\d{1,4}(?![A-Za-z0-9])|"
    r"第\s*\d{1,4}\s*[话話集回]|(?<![A-Za-z0-9])EP\.?\s*\d{1,4}(?![A-Za-z0-9])|"
    r"[\[\(【]\s*\d{1,3}(?:\s*\(\d{1,4}\))?(?:v\d)?(?:\s*END|\s*Fin|\s*完)?\s*[\]\)】]|"
    r"(?:^|\s)-\s*\d{1,3}(?:v\d)?(?=$|\s|[\[\(（【\.])",
    re.I,
)
_TECH_RELEASE_MARKER_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:2160p|1080p|720p|480p|4K|UHD|WEB-?DL|WEBRip|Blu-?Ray|BDRip|REMUX|HDTV|x264|x265|H[\s.]?264|H[\s.]?265|HEVC|AVC|AV1|DDP?)(?![A-Za-z0-9])",
    re.I,
)
_VIDEO_HEIGHT_NUMS = frozenset({480, 576, 720, 1080, 2160})
_DUAL_EP_RE = re.compile(r"[\[\(【]\s*(?P<rel>\d{1,3})\s*[\(（]\s*(?P<abs>\d{1,4})\s*[\)）]\s*[\]\)】]")

_CN_SEASON_MAP = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
    "十一": 11, "十二": 12,
}
_ROMAN_SEASON_MAP = {"II": 2, "III": 3, "IV": 4}

_EXPLICIT_WORD_SEASON_PATTERNS = [
    re.compile(r"第\s*(?P<s>\d{1,2}|十[一二]?|[一二三四五六七八九十])\s*[季期部]"),
    re.compile(r"(?<![A-Za-z0-9])Season\s*(?P<s>\d{1,2})(?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?P<s>\d{1,2})(?:st|nd|rd|th)\s*Season(?![A-Za-z0-9])", re.I),
    # Standalone S2/S02/S3 token (not followed by E\d, e.g. '[... S3][01(49)]' or 'Show.S02.1080p')
    re.compile(r"(?<![A-Za-z0-9])S(?P<s>0?[1-9]|1[0-9])(?![A-Za-z0-9])", re.I),
    # Roman season markers only when start/whitespace-delimited and followed by a separator or end.
    re.compile(r"(?:\s|^)(?P<roman>II|III|IV)(?=$|[\s/\[\(（【\-–—:])"),
]

_MULTI_SEASON_RANGE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"S(?P<s1>\d{1,2})\s*[-~～—–]\s*S(?P<s2>\d{1,2})"
    r"|"
    r"Season\s*(?P<s3>\d{1,2})\s*(?:"
    r"[-~～—–]\s*Season\s*(?P<s4>\d{1,2})"
    r"|"
    r"[-~～—–](?P<s5>[1-9]|1\d)(?!\d)"
    r")"
    r")(?![A-Za-z0-9])",
    re.I,
)

# Ordered from most specific to most general
_EPISODE_PATTERNS = [
    re.compile(r"S(?P<season>\d{1,2})\s*E(?P<ep>\d{1,4})(?!\d)", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?P<season>\d{1,2})x(?P<ep>\d{1,4})(?![A-Za-z0-9])", re.I),
    # Dual season+absolute notation like [01(49)] or [12(60)] -> capture season-relative episode first
    re.compile(r"[\[\(【]\s*(?P<ep>\d{1,3})\s*[\(（]\s*\d{1,4}\s*[\)）]\s*[\]\)】]"),
    re.compile(r"第\s*(?P<ep>\d{1,4})\s*[话話集回]"),
    re.compile(r"(?<![A-Za-z0-9])EP\.?\s*(?P<ep>\d{1,4})(?:v\d)?(?![A-Za-z0-9])", re.I),
    re.compile(r"[\[\(【]\s*(?P<ep>\d{1,3})(?:v\d)?(?:\s*END|\s*Fin|\s*完)?\s*[\]\)】]", re.I),
    re.compile(r"(?:^|[\s\-_])-\s*(?P<ep>\d{1,3})(?:v\d)?(?:\s*END|\s*Fin|\s*完)?(?=$|[\s\-_\[\(（【\.])", re.I),
    re.compile(r"[\s._]+(?P<ep>\d{2,3})(?:v\d)?(?:\s*END|\s*Fin|\s*完)?(?=$|[\s\-_\[\(（【\.])", re.I),
]

_OVA_RE = re.compile(
    r"(^|[\s._\-\[\(【])(OVA|OAD|SP|Special)(?:[\s._\-]*(?P<ep>\d{1,3}))?([\s._\-\]\)】]|$)",
    re.I,
)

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
    re.compile(r"(?<![A-Za-z0-9])(?:3840[x×]2160|1920[x×]1080|1280[x×]720|(?:BD|WEB|HD|TV|UHD)?(?:2160p|1080p|1080i|720p|480p)|4K|UHD|FHD)(?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?:x264|x265|H[\s.]?264|H[\s.]?265|HEVC|AVC|AV1|Ma10p|Hi10p|10-?bit|8-?bit|MP4|MKV|FLAC|AAC2?(?:[\s.]0)?|AC3|DTS(?:-HD)?|DDP?\s*5[\s.]1|DDP?\s*2[\s.]0|DD\s*7[\s.]1|5[\s.]1|7[\s.]1|2[\s.]0|2[\s.]1|6CH|2CH|60fps|30fps|24fps|HDR10\+?|HDR|BIG5|GB)(?![A-Za-z0-9])", re.I),
    re.compile(r"\d{1,2}月新番"),
    re.compile(r"(?<![A-Za-z0-9])(?:Season\s*\d{1,2}|S\d{1,2}(?!\s*E\d)|\d{1,2}(?:st|nd|rd|th)\s*(?:Season|Cour|Part)|Part\s*\d{1,2}|Cour\s*\d{1,2}|Vol\.?\s*\d{1,2})(?![A-Za-z0-9])", re.I),
    re.compile(r"第\s*[一二三四五六七八九十\d]{1,2}\s*[季期部]"),
    re.compile(r"(?<![0-9])(?:19\d{2}|20\d{2})(?![0-9])"),
]


@dataclass
class ParsedMediaFile:
    abs_path: str
    rel_path: str = ""
    ext: str = ""
    size_bytes: int = 0
    is_subtitle: bool = False
    lang_tag: str = ""
    season: int | None = None
    episode: int | None = None
    is_ova: bool = False
    role: str = MEDIA_ROLE_MAIN
    extra_kind: str = ""


MediaFile = ParsedMediaFile


def _strip_noise(text: str) -> str:
    cleaned = text
    for pat in _NOISE_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    return cleaned


def _parse_season_token(tok: str) -> int | None:
    s = (tok or "").strip()
    if not s:
        return None
    if s.isdigit():
        n = int(s)
        return n if 1 <= n <= 30 else None
    return _CN_SEASON_MAP.get(s)


def extract_explicit_season(title: str) -> int | None:
    """Extract an explicit season number from CJK ('第三季'/'第3期') or EN ('Season 3'/'S3'/'S03E01') markers.
    When both a CJK/word season ('第三季') and a TMDB-merged 'S01E52' appear, prefer the word season."""
    raw = (title or "").strip()
    if not raw:
        return None
    if _MULTI_SEASON_RANGE_RE.search(raw):
        return None
    for pat in _EXPLICIT_WORD_SEASON_PATTERNS:
        m = pat.search(raw)
        if m:
            gd = m.groupdict()
            roman = gd.get("roman")
            if roman:
                return _ROMAN_SEASON_MAP.get(roman.upper())
            val = _parse_season_token(gd.get("s") or "")
            if val is not None:
                return val
    m_se = re.search(r"S(?P<season>\d{1,2})\s*E(?P<ep>\d{1,4})(?!\d)", raw, re.I)
    if m_se:
        s = int(m_se.group("season"))
        return s if 1 <= s <= 30 else None
    m_x = re.search(r"(?<![A-Za-z0-9])(?P<season>\d{1,2})x(?P<ep>\d{1,4})(?![A-Za-z0-9])", raw, re.I)
    if m_x:
        s = int(m_x.group("season"))
        return s if 1 <= s <= 30 else None
    return None


def extract_season_range(title: str) -> tuple[int, int] | None:
    """Detect multi-season boxset range like S01-S05 or Season 1-3."""
    m = _MULTI_SEASON_RANGE_RE.search(title or "")
    if not m:
        return None
    a = int(m.group("s1") or m.group("s3") or 0)
    b = int(m.group("s2") or m.group("s4") or m.group("s5") or 0)
    if 1 <= a < b <= 30:
        return a, b
    return None


def extract_pack_ep_range(title: str) -> tuple[int, int] | None:
    """Extract numeric (start_ep, end_ep) from multi-episode pack titles like '[01-24 合集]' or '[25-48]'."""
    raw = (title or "").strip()
    if not raw:
        return None
    cleaned = _strip_noise(raw)
    for pat in _RANGE_PATTERNS:
        m = pat.search(cleaned)
        if m:
            s_val = int(m.group("start"))
            e_val = int(m.group("end"))
            if 0 <= s_val < e_val <= 999 and (e_val - s_val) >= 1:
                return s_val, e_val
    return None


def extract_dual_ep_offset(title: str) -> int | None:
    """Extract exact positive episode offset from dual-numbered titles like '[01(49)]' -> 48 or '[12(60)]' -> 48."""
    m = _DUAL_EP_RE.search(title or "")
    if not m:
        return None
    rel_ep = int(m.group("rel"))
    abs_ep = int(m.group("abs"))
    if 1 <= rel_ep < abs_ep <= 2000:
        return abs_ep - rel_ep
    return None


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
        m_sr = re.search(r"S(\d{1,2})\s*[-~～+&]\s*S(\d{1,2})", raw, re.I)
        if m_sr:
            return True, f"S{int(m_sr.group(1)):02d}-S{int(m_sr.group(2)):02d}"
        if re.search(r"(?<![A-Za-z])BDMV(?![A-Za-z])", raw, re.I):
            return True, "BDMV 合集"
        return True, "合集"
    # Standalone Western season release (e.g. 'Stranger Things S02 1080p WEB-DL' with no episode marker) is a season pack!
    if _WESTERN_SEASON_ONLY_RE.search(raw) and _TECH_RELEASE_MARKER_RE.search(raw) and not _EXPLICIT_EP_PRESENCE_RE.search(raw):
        return True, "全季合集"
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

    # Detect explicit CJK/word season ('第三季', '第3期', 'Season 3', 'S3') BEFORE noise stripping
    word_season = extract_explicit_season(stem)

    # Check explicit SxxExx before noise stripping so S02E05 preserves season=2
    m_se = re.search(r"S(?P<season>\d{1,2})\s*E(?P<ep>\d{1,4})(?!\d)", stem, re.I)
    is_pack, _ = detect_pack_info(stem) if ignore_packs else (False, "")
    ova_m = _OVA_RE.search(stem)
    is_ova = bool(ova_m)

    if is_pack:
        # Packs cover multiple episodes and must NEVER carry a single episode number
        s = word_season if word_season is not None else default_season
        return s, None, is_ova

    if m_se:
        s_se = int(m_se.group("season"))
        # Prefer explicit CJK/word season ('第三季' + 'S01E52' -> season 3) when word_season > 1 and S01 is absolute
        s = word_season if (word_season is not None and word_season > 1 and s_se == 1) else s_se
        ep = int(m_se.group("ep")) + int(episode_offset)
        if ep >= 0:
            return s, ep, is_ova

    if ova_m and ova_m.group("ep"):
        ep = int(ova_m.group("ep")) + int(episode_offset)
        if 0 <= ep <= 2000:
            return 0, ep, True

    cleaned = _strip_noise(stem)
    eff_season = word_season if word_season is not None else default_season

    for idx_p, pat in enumerate(_EPISODE_PATTERNS):
        m = pat.search(cleaned)
        if m:
            gd = m.groupdict()
            s = int(gd["season"]) if gd.get("season") else eff_season
            raw_ep_num = int(gd["ep"])
            # Guard loose patterns (trailing '- 720' / ' 85') against video heights like 480/720/1080/2160
            if idx_p >= 5 and raw_ep_num in _VIDEO_HEIGHT_NUMS:
                continue
            ep = raw_ep_num + int(episode_offset)
            if 0 <= ep <= 2000:
                return s, ep, is_ova

    if ova_m and ova_m.group("ep"):
        return 0, int(ova_m.group("ep")), True
    return eff_season, None, is_ova


def extract_subtitle_lang(filename: str) -> str:
    stem = os.path.splitext(os.path.basename(filename))[0]
    for pat, code in _SUB_LANG_PATTERNS:
        if pat.search(stem):
            return code
    return ""


def _match_extra_filename(stem: str) -> str:
    for pat, kind in _EXTRA_FILENAME_RULES:
        if pat.search(stem):
            return kind
    return ""


def _match_special_filename(stem: str) -> bool:
    return any(pat.search(stem) for pat in _SPECIAL_FILENAME_PATTERNS)


def classify_media_file(rel_path: str, abs_path: str = "") -> tuple[str, str]:
    """Classify a media or sidecar file by relative path and filename into (role, extra_kind)."""
    target = (rel_path or abs_path or "").replace("\\", "/").strip()
    parts = [p for p in target.split("/") if p and p != "."]
    filename = parts[-1] if parts else os.path.basename(abs_path)
    dir_parts = parts[:-1]
    stem, ext = os.path.splitext(filename)
    ext_lower = ext.lower()

    if ext_lower in AUDIO_EXTS:
        if _THEME_OP_RE.search(stem):
            return MEDIA_ROLE_THEME_MUSIC, "op"
        if _THEME_ED_RE.search(stem):
            return MEDIA_ROLE_THEME_MUSIC, "ed"
        return MEDIA_ROLE_THEME_MUSIC, "theme_music"

    if ext_lower in SIDE_ASSET_EXTS:
        return MEDIA_ROLE_SIDE_ASSET, ""

    norm_dirs = [seg.strip().strip("[]()【】（）").strip().lower() for seg in dir_parts]

    if ext_lower not in VIDEO_EXTS and ext_lower not in SUBTITLE_EXTS and ext_lower != "":
        if any(d in _SIDE_ASSET_DIRS or d in _THEME_MUSIC_DIRS for d in norm_dirs):
            return MEDIA_ROLE_SIDE_ASSET, ""

    extra_kind = _match_extra_filename(stem)
    if extra_kind:
        return MEDIA_ROLE_EXTRA, extra_kind

    for seg, seg_clean in zip(dir_parts, norm_dirs):
        if seg_clean in _EXTRA_DIR_MAP:
            return MEDIA_ROLE_EXTRA, _EXTRA_DIR_MAP[seg_clean]
        dir_extra_kind = _match_extra_filename(seg)
        if dir_extra_kind:
            return MEDIA_ROLE_EXTRA, dir_extra_kind

    if any(d in _SPECIAL_DIRS for d in norm_dirs):
        return MEDIA_ROLE_SPECIAL, "special"

    if _match_special_filename(stem):
        return MEDIA_ROLE_SPECIAL, "special"

    if ext_lower in VIDEO_EXTS or ext_lower in SUBTITLE_EXTS or ext_lower == "":
        return MEDIA_ROLE_MAIN, ""

    return MEDIA_ROLE_SIDE_ASSET, ""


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
    min_bytes = max(0, int(min_video_mb)) * 1024 * 1024

    def _inspect(fpath: str, rel: str) -> None:
        ext = os.path.splitext(fpath)[1].lower()
        base = os.path.basename(fpath)
        try:
            sz = os.path.getsize(fpath)
        except OSError:
            return
        if ext in VIDEO_EXTS:
            role, extra_kind = classify_media_file(rel, fpath)
            if not allow_ova_names and (role == MEDIA_ROLE_EXTRA or _JUNK_RE.search(base)):
                return
            if sz < min_bytes:
                return
            videos.append(
                ParsedMediaFile(
                    abs_path=fpath,
                    rel_path=rel,
                    ext=ext.lstrip("."),
                    size_bytes=sz,
                    is_ova=(role == MEDIA_ROLE_SPECIAL),
                    role=role,
                    extra_kind=extra_kind,
                )
            )
        elif keep_subtitles and ext in SUBTITLE_EXTS:
            role, extra_kind = classify_media_file(rel, fpath)
            subtitles.append(
                ParsedMediaFile(
                    abs_path=fpath,
                    rel_path=rel,
                    ext=ext.lstrip("."),
                    size_bytes=sz,
                    is_subtitle=True,
                    lang_tag=extract_subtitle_lang(base),
                    is_ova=(role == MEDIA_ROLE_SPECIAL),
                    role=role,
                    extra_kind=extra_kind,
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


def scan_bd_source(
    source_path: str,
    *,
    min_video_mb: int = 0,
    keep_subtitles: bool = True,
) -> dict[str, list[MediaFile]]:
    """Scan a BD/release file or directory and classify all assets into main/special/extra/subtitles/theme_music/side_assets."""
    buckets: dict[str, list[MediaFile]] = {
        "main": [],
        "special": [],
        "extra": [],
        "subtitles": [],
        "theme_music": [],
        "side_assets": [],
    }
    min_bytes = max(0, int(min_video_mb)) * 1024 * 1024

    def _inspect(fpath: str, rel: str) -> None:
        ext = os.path.splitext(fpath)[1].lower()
        base = os.path.basename(fpath)
        if _has_incomplete_suffix(base):
            return
        try:
            sz = os.path.getsize(fpath)
        except OSError:
            return

        role, extra_kind = classify_media_file(rel, fpath)

        if ext in VIDEO_EXTS:
            if sz < min_bytes:
                return
            item = ParsedMediaFile(
                abs_path=fpath,
                rel_path=rel,
                ext=ext.lstrip("."),
                size_bytes=sz,
                is_ova=(role == MEDIA_ROLE_SPECIAL),
                role=role,
                extra_kind=extra_kind,
            )
            if role == MEDIA_ROLE_EXTRA:
                buckets["extra"].append(item)
            elif role == MEDIA_ROLE_SPECIAL:
                buckets["special"].append(item)
            else:
                buckets["main"].append(item)
        elif keep_subtitles and ext in SUBTITLE_EXTS:
            buckets["subtitles"].append(
                ParsedMediaFile(
                    abs_path=fpath,
                    rel_path=rel,
                    ext=ext.lstrip("."),
                    size_bytes=sz,
                    is_subtitle=True,
                    lang_tag=extract_subtitle_lang(base),
                    is_ova=(role == MEDIA_ROLE_SPECIAL),
                    role=role,
                    extra_kind=extra_kind,
                )
            )
        elif ext in AUDIO_EXTS or role == MEDIA_ROLE_THEME_MUSIC:
            buckets["theme_music"].append(
                ParsedMediaFile(
                    abs_path=fpath,
                    rel_path=rel,
                    ext=ext.lstrip("."),
                    size_bytes=sz,
                    role=MEDIA_ROLE_THEME_MUSIC,
                    extra_kind=extra_kind,
                )
            )
        elif ext in SIDE_ASSET_EXTS or role == MEDIA_ROLE_SIDE_ASSET:
            buckets["side_assets"].append(
                ParsedMediaFile(
                    abs_path=fpath,
                    rel_path=rel,
                    ext=ext.lstrip("."),
                    size_bytes=sz,
                    role=MEDIA_ROLE_SIDE_ASSET,
                    extra_kind="",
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

    for key in ("main", "special", "extra", "subtitles", "side_assets"):
        buckets[key].sort(key=lambda x: x.rel_path)
    buckets["theme_music"].sort(
        key=lambda x: (
            0 if x.extra_kind in {"op", "ed"} else (1 if "theme" in os.path.basename(x.rel_path).lower() else 2),
            x.rel_path,
        )
    )
    return buckets


def _has_incomplete_suffix(filename: str) -> bool:
    return os.path.basename(filename).lower().endswith(_INCOMPLETE_DOWNLOAD_SUFFIXES)


def has_incomplete_files(source_path: str) -> list[str]:
    """Return incomplete-download markers for a file (with sidecars) or directory tree."""
    if os.path.isfile(source_path):
        matches: list[str] = []
        if _has_incomplete_suffix(source_path):
            matches.append(source_path)
        for sidecar_suffix in (".!qB", ".aria2"):
            sidecar_path = source_path + sidecar_suffix
            if os.path.exists(sidecar_path):
                matches.append(sidecar_path)
        return matches

    if not os.path.isdir(source_path):
        return []

    matches = []
    for root, dirs, files in os.walk(source_path):
        dirs.sort()
        files.sort()
        for filename in files:
            if _has_incomplete_suffix(filename):
                abs_path = os.path.join(root, filename)
                matches.append(os.path.relpath(abs_path, source_path))
    return sorted(matches)


def _verify_iso_bmff(file_path: str, file_size: int) -> tuple[bool, str]:
    offset = 0
    seen_ftyp = False
    seen_moov = False
    seen_mdat = False
    moov_size = 0
    mdat_payloads: list[tuple[int, int]] = []

    with open(file_path, "rb") as fh:
        for _ in range(256):
            if offset >= file_size:
                break
            fh.seek(offset)
            header = fh.read(8)
            if len(header) != 8:
                return False, "MP4 容器头部不完整"

            raw_size = int.from_bytes(header[:4], "big")
            box_type = header[4:8]
            if not all(0x20 <= byte <= 0x7E for byte in box_type):
                return False, "MP4 容器 box 类型非法"

            header_size = 8
            if raw_size == 1:
                extended_size = fh.read(8)
                if len(extended_size) != 8:
                    return False, "MP4 扩展 box 头部不完整"
                box_size = int.from_bytes(extended_size, "big")
                header_size = 16
                if box_size < header_size:
                    return False, "MP4 容器 box 大小非法"
            elif raw_size == 0:
                box_size = file_size - offset
            else:
                box_size = raw_size
                if box_size < header_size:
                    return False, "MP4 容器 box 大小非法"

            if box_size <= 0 or offset + box_size > file_size:
                if box_type == b"moov":
                    return False, "moov box 越过文件末尾（文件可能已截断）"
                return False, "MP4 容器 box 越过文件末尾（文件可能已截断）"

            if box_type == b"ftyp":
                seen_ftyp = True
            elif box_type == b"moov":
                seen_moov = True
                moov_size = box_size
            elif box_type == b"mdat":
                seen_mdat = True
                payload_size = box_size - header_size
                mdat_payloads.append((offset + header_size, payload_size))
            offset += box_size

        if offset < file_size:
            return False, "MP4 顶层 box 数量超过校验上限"

        if not seen_ftyp or not seen_moov or not seen_mdat:
            return False, "MP4 缺少 ftyp/moov/mdat 容器 box"
        if moov_size < 32:
            return False, "MP4 moov box 大小不足"
        if file_size >= 1024 * 1024:
            for payload_offset, payload_size in mdat_payloads:
                if payload_size < 4096:
                    continue
                fh.seek(payload_offset)
                sample = fh.read(4096)
                if len(sample) == 4096 and not any(sample):
                    return False, "MP4 mdat 初始数据全为零（下载可能未完成）"
                break

    return True, "OK"


def _verify_ebml(file_path: str, file_size: int) -> tuple[bool, str]:
    with open(file_path, "rb") as fh:
        if fh.read(4) != b"\x1a\x45\xdf\xa3":
            return False, "MKV/WebM 容器文件头非法"
        if file_size >= 1024 * 1024:
            samples = []
            for offset in (file_size // 4, (file_size * 3) // 4):
                fh.seek(offset)
                samples.append(fh.read(4096))
            if all(not any(sample) for sample in samples):
                return False, "MKV/WebM 容器采样区全为零（下载可能未完成）"
    return True, "OK"


def _verify_transport_stream(file_path: str) -> tuple[bool, str]:
    with open(file_path, "rb") as fh:
        for first_offset, stride in ((0, 188), (0, 192), (4, 192)):
            synced = True
            for packet_index in range(3):
                fh.seek(first_offset + packet_index * stride)
                if fh.read(1) != b"\x47":
                    synced = False
                    break
            if synced:
                return True, "OK"
    return False, "TS/M2TS 视频包同步字节校验失败"


def verify_media_container_integrity(file_path: str) -> tuple[bool, str]:
    """Verify media container structure natively, then optionally probe a video stream with ffprobe."""
    if not os.path.exists(file_path):
        return False, "媒体文件不存在"
    if not os.path.isfile(file_path):
        return False, "路径不是媒体文件"
    try:
        file_size = os.path.getsize(file_path)
    except OSError:
        return False, "无法读取媒体文件大小"
    if file_size <= 0:
        return False, "媒体文件为空"

    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext in {".mp4", ".m4v", ".mov"}:
            ok, reason = _verify_iso_bmff(file_path, file_size)
        elif ext in {".mkv", ".webm"}:
            ok, reason = _verify_ebml(file_path, file_size)
        elif ext == ".avi":
            with open(file_path, "rb") as fh:
                header = fh.read(12)
            ok = len(header) == 12 and header[:4] == b"RIFF" and header[8:12] == b"AVI "
            reason = "OK" if ok else "AVI 容器文件头非法"
        elif ext in {".ts", ".m2ts"}:
            ok, reason = _verify_transport_stream(file_path)
        elif ext in VIDEO_EXTS:
            with open(file_path, "rb") as fh:
                head = fh.read(4096)
            ok = bool(head) and any(head)
            reason = "OK" if ok else "视频文件头部全为零"
        else:
            return False, "不支持的媒体容器格式"
    except OSError:
        return False, "无法读取媒体文件"

    if not ok:
        return False, reason

    if shutil.which("ffprobe"):
        command = [
            "ffprobe",
            "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=codec_name",
            "-of", "default=nw=1:nk=1",
            file_path,
        ]
        try:
            completed = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=8,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False, "ffprobe 视频流校验失败"
        if completed.returncode != 0 or not (completed.stdout or "").strip():
            return False, "ffprobe 视频流校验失败"

    return True, "OK"
