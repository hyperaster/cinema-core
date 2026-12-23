# -*- coding: utf-8 -*-
"""Unified 3-template path and filename renderer with rich metadata variables."""
from __future__ import annotations

import os
import re
from typing import Any

_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MULTI_SPACE_RE = re.compile(r"\s{2,}")


def sanitize_segment(text: str) -> str:
    s = (text or "").strip()
    s = _ILLEGAL_CHARS_RE.sub(" ", s)
    s = _MULTI_SPACE_RE.sub(" ", s).strip(" .")
    return s or "UNTITLED"


def select_root_and_template(media_type: str, anime_kind: str = "") -> tuple[str, str]:
    """Return (root_dir_setting_key, template_setting_key)."""
    mt = (media_type or "movie").lower()
    if mt == "movie":
        return "dir_movie", "tpl_movie"
    if mt == "tv":
        return "dir_tv", "tpl_series"
    if mt == "anime":
        ak = (anime_kind or "tv").lower()
        if ak == "movie":
            return "dir_movie", "tpl_movie"
        if ak == "ova":
            return "dir_anime", "tpl_ova"
        return "dir_anime", "tpl_series"
    return "dir_movie", "tpl_movie"


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return ""


def render_target_path(
    settings: dict[str, Any],
    *,
    media_type: str,
    anime_kind: str = "",
    title: str = "",
    original_title: str = "",
    year: str = "",
    season: int = 1,
    episode: int = 1,
    ext: str = "mkv",
    lang: str = "",
    resolution: str = "",
    codec: str = "",
    subgroup: str = "",
    tmdb_id: str = "",
    bgm_id: str = "",
    imdb_id: str = "",
) -> str:
    root_key, tpl_key = select_root_and_template(media_type, anime_kind)
    root_dir = str(settings.get(root_key) or "").strip().rstrip("/")
    tpl = str(settings.get(tpl_key) or "").strip()

    if not tpl:
        legacy_map = {
            "tpl_series": "tpl_tv" if media_type == "tv" else "tpl_anime_tv",
            "tpl_ova": "tpl_anime_ova",
        }
        legacy_key = legacy_map.get(tpl_key, "")
        if legacy_key:
            tpl = str(settings.get(legacy_key) or "").strip()

    if not tpl:
        raise ValueError(f"未配置整理命名模板: {tpl_key}")

    clean_title = sanitize_segment(title or original_title)
    clean_orig = sanitize_segment(original_title or title)
    clean_year = re.sub(r"[^0-9]", "", str(year or ""))[:4] or "0000"
    clean_ext = ext.lstrip(".").lower() or "mkv"
    full_ext = f"{lang}.{clean_ext}" if lang else clean_ext
    s_int = int(season or 0) if (media_type == "anime" and anime_kind == "ova") else int(season or 1)
    e_int = int(episode or 1)
    clean_sg = sanitize_segment(subgroup) if subgroup else ""

    ctx = _SafeDict(
        title=clean_title,
        original_title=clean_orig,
        jp_title=clean_orig,
        year=clean_year,
        season=s_int,
        season_02=f"{s_int:02d}",
        episode=e_int,
        episode_02=f"{e_int:02d}",
        season_episode=f"S{s_int:02d}E{e_int:02d}",
        ext=full_ext,
        raw_ext=clean_ext,
        lang=lang,
        resolution=str(resolution or "").upper(),
        codec=str(codec or "").upper(),
        subgroup=clean_sg,
        tmdb_id=str(tmdb_id or ""),
        bgm_id=str(bgm_id or ""),
        imdb_id=str(imdb_id or ""),
        media_type=str(media_type or "").upper(),
    )

    try:
        rendered = tpl.format_map(ctx).strip()
    except Exception as e:
        raise ValueError(f"模板渲染失败 ({tpl_key}): {e}")

    # Always preserve the original file extension (plus subtitle lang tag) automatically;
    # users no longer need to write {ext} in naming templates.
    has_ext_token = "{ext}" in tpl or "{raw_ext}" in tpl
    if not has_ext_token:
        suffix = f".{full_ext}"
        if not rendered.lower().endswith(suffix.lower()):
            rendered = f"{rendered}{suffix}"

    if rendered.startswith("/"):
        return os.path.normpath(rendered)
    if not root_dir:
        raise ValueError(f"未配置目标媒体库目录: {root_key}")
    return os.path.normpath(os.path.join(root_dir, rendered.lstrip("/")))


def build_template_previews(settings: dict[str, Any]) -> dict[str, str]:
    """Generate live preview paths for Movie/Anime Film, TV/Anime TV, and Anime OVA."""
    samples = [
        ("movie", dict(media_type="movie", title="星际穿越", original_title="Interstellar", year="2014", resolution="2160P", codec="HEVC", tmdb_id="157336", ext="mkv")),
        ("anime_movie", dict(media_type="anime", anime_kind="movie", title="你的名字。", original_title="君の名は。", year="2016", resolution="1080P", codec="HEVC", subgroup="LoliHouse", bgm_id="160209", ext="mkv")),
        ("tv", dict(media_type="tv", title="绝命毒师", original_title="Breaking Bad", year="2008", season=1, episode=3, resolution="1080P", codec="H264", tmdb_id="1396", ext="mkv")),
        ("anime_tv", dict(media_type="anime", anime_kind="tv", title="葬送的芙莉莲", original_title="葬送のフリーレン", year="2023", season=1, episode=12, resolution="1080P", codec="HEVC", subgroup="ANi", bgm_id="400602", ext="mkv")),
        ("anime_ova", dict(media_type="anime", anime_kind="ova", title="紫罗兰永恒花园", original_title="ヴァイオレット・エヴァーガーデン", year="2018", season=0, episode=1, resolution="1080P", codec="HEVC", subgroup="LoliHouse", bgm_id="211088", ext="mkv")),
    ]
    out: dict[str, str] = {}
    for key, kw in samples:
        try:
            out[key] = render_target_path(settings, **kw)
        except Exception as e:
            out[key] = f"错误: {e}"
    return out
