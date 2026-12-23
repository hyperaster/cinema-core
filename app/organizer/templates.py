# -*- coding: utf-8 -*-
"""Unified 5-template path and filename renderer for Movie, TV, Anime TV, Anime Movie, and Anime OVA."""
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


def select_template_key(media_type: str, anime_kind: str = "") -> str:
    mt = (media_type or "movie").lower()
    if mt == "movie":
        return "tpl_movie"
    if mt == "tv":
        return "tpl_tv"
    if mt == "anime":
        ak = (anime_kind or "tv").lower()
        if ak == "movie":
            return "tpl_anime_movie"
        if ak == "ova":
            return "tpl_anime_ova"
        return "tpl_anime_tv"
    return "tpl_movie"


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
    tmdb_id: str = "",
    bgm_id: str = "",
) -> str:
    tpl_key = select_template_key(media_type, anime_kind)
    tpl = str(settings.get(tpl_key) or "").strip()
    if not tpl:
        raise ValueError(f"未配置整理命名模板: {tpl_key}")

    clean_title = sanitize_segment(title or original_title)
    clean_orig = sanitize_segment(original_title or title)
    clean_year = re.sub(r"[^0-9]", "", str(year or ""))[:4] or "0000"
    clean_ext = ext.lstrip(".").lower() or "mkv"
    full_ext = f"{lang}.{clean_ext}" if lang else clean_ext

    ctx = _SafeDict(
        title=clean_title,
        original_title=clean_orig,
        jp_title=clean_orig,
        year=clean_year,
        season=int(season or 1),
        episode=int(episode or 1),
        ext=full_ext,
        raw_ext=clean_ext,
        lang=lang,
        tmdb_id=str(tmdb_id or ""),
        bgm_id=str(bgm_id or ""),
    )

    try:
        rendered = tpl.format_map(ctx)
    except Exception as e:
        raise ValueError(f"模板渲染失败 ({tpl_key}): {e}")

    # Normalize path while preserving leading slash
    return os.path.normpath(rendered)


def build_template_previews(settings: dict[str, Any]) -> dict[str, str]:
    """Generate live preview paths for all 5 media templates."""
    samples = [
        ("tpl_movie", dict(media_type="movie", title="星际穿越", original_title="Interstellar", year="2014", ext="mkv")),
        ("tpl_tv", dict(media_type="tv", title="绝命毒师", original_title="Breaking Bad", year="2008", season=1, episode=3, ext="mkv")),
        ("tpl_anime_tv", dict(media_type="anime", anime_kind="tv", title="葬送的芙莉莲", original_title="葬送のフリーレン", year="2023", season=1, episode=12, ext="mkv")),
        ("tpl_anime_movie", dict(media_type="anime", anime_kind="movie", title="你的名字。", original_title="君の名は。", year="2016", ext="mkv")),
        ("tpl_anime_ova", dict(media_type="anime", anime_kind="ova", title="紫罗兰永恒花园", original_title="ヴァイオレット・エヴァーガーデン", year="2018", season=0, episode=1, ext="mkv")),
    ]
    out: dict[str, str] = {}
    for key, kw in samples:
        try:
            out[key] = render_target_path(settings, **kw)
        except Exception as e:
            out[key] = f"错误: {e}"
    return out
