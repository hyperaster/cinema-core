# -*- coding: utf-8 -*-
"""Unified & split naming template path renderer with rich metadata variables."""
from __future__ import annotations

import os
import re
from typing import Any

_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MULTI_SPACE_RE = re.compile(r"\s{2,}")
_MULTI_SLASH_RE = re.compile(r"/+")


def sanitize_segment(text: str) -> str:
    s = (text or "").strip()
    s = _ILLEGAL_CHARS_RE.sub(" ", s)
    s = _MULTI_SPACE_RE.sub(" ", s).strip(" .")
    return s or "UNTITLED"


def select_root_and_template(
    media_type: str,
    anime_kind: str = "",
    *,
    split_naming_templates: bool = False,
) -> tuple[str, str]:
    """Return (root_dir_setting_key, template_setting_key)."""
    mt = (media_type or "movie").lower()
    if mt == "movie":
        root_key = "dir_movie"
        split_tpl = "tpl_movie"
    elif mt == "tv":
        root_key = "dir_tv"
        split_tpl = "tpl_tv"
    elif mt == "anime":
        ak = (anime_kind or "tv").lower()
        if ak == "movie":
            root_key = "dir_movie"
            split_tpl = "tpl_movie"
        elif ak == "ova":
            root_key = "dir_anime"
            split_tpl = "tpl_ova"
        else:
            root_key = "dir_anime"
            split_tpl = "tpl_anime_tv"
    else:
        root_key = "dir_movie"
        split_tpl = "tpl_movie"

    return root_key, (split_tpl if split_naming_templates else "tpl_unified")


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return ""


def _resolve_template_string(
    settings: dict[str, Any],
    tpl_key: str,
    media_type: str,
    anime_kind: str,
) -> str:
    tpl = str(settings.get(tpl_key) or "").strip()
    if tpl:
        return tpl
    if tpl_key == "tpl_unified":
        return "{year}-{original_title}/{season_episode}"
    legacy_map = {
        "tpl_tv": "tpl_series",
        "tpl_anime_tv": "tpl_series",
        "tpl_ova": "tpl_anime_ova",
    }
    alt_key = legacy_map.get(tpl_key, "")
    if alt_key:
        tpl = str(settings.get(alt_key) or "").strip()
        if tpl:
            return tpl
    mt = (media_type or "movie").lower()
    ak = (anime_kind or "").lower()
    if mt == "movie" or (mt == "anime" and ak == "movie"):
        return "{year}-{original_title}"
    if mt == "anime" and ak == "ova":
        return "{year}-{original_title}/S00E{episode:02d}"
    return "{year}-{original_title}/S{season:02d}E{episode:02d}"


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
    split_mode = bool(settings.get("split_naming_templates", False))
    mt = (media_type or "movie").lower()
    ak = (anime_kind or ("tv" if mt == "anime" else "")).lower()
    is_single_film = mt == "movie" or (mt == "anime" and ak == "movie")

    root_key, tpl_key = select_root_and_template(mt, ak, split_naming_templates=split_mode)
    root_dir = str(settings.get(root_key) or "").strip().rstrip("/")
    tpl = _resolve_template_string(settings, tpl_key, mt, ak)
    if not tpl:
        raise ValueError(f"未配置整理命名模板: {tpl_key}")

    clean_title = sanitize_segment(title or original_title)
    clean_orig = sanitize_segment(original_title or title)
    clean_year = re.sub(r"[^0-9]", "", str(year or ""))[:4] or "0000"
    clean_ext = ext.lstrip(".").lower() or "mkv"
    full_ext = f"{lang}.{clean_ext}" if lang else clean_ext
    s_int = 0 if (mt == "anime" and ak == "ova") else int(season or 1)
    e_int = int(episode or 1)
    clean_sg = sanitize_segment(subgroup) if subgroup else ""
    clean_tmdb = re.sub(r"[^0-9A-Za-z_-]", "", str(tmdb_id or ""))
    clean_bgm = re.sub(r"[^0-9A-Za-z_-]", "", str(bgm_id or ""))
    clean_imdb = re.sub(r"[^0-9A-Za-z_-]", "", str(imdb_id or ""))
    clean_res = sanitize_segment(str(resolution or "")) if str(resolution or "") else ""
    clean_codec = sanitize_segment(str(codec or "")) if str(codec or "") else ""

    # In unified mode, single films omit {season_episode} so one template cleanly serves both movies & series
    se_str = "" if is_single_film else f"S{s_int:02d}E{e_int:02d}"

    ctx = _SafeDict(
        title=clean_title,
        original_title=clean_orig,
        jp_title=clean_orig,
        year=clean_year,
        season=s_int,
        season_02=f"{s_int:02d}",
        episode=e_int,
        episode_02=f"{e_int:02d}",
        season_episode=se_str,
        ext=full_ext,
        raw_ext=clean_ext,
        lang=lang,
        resolution=clean_res.upper(),
        codec=clean_codec.upper(),
        subgroup=clean_sg,
        tmdb_id=clean_tmdb,
        bgm_id=clean_bgm,
        imdb_id=clean_imdb,
        media_type=str(media_type or "").upper(),
    )

    try:
        rendered = tpl.format_map(ctx).strip()
    except Exception as e:
        raise ValueError(f"模板渲染失败 ({tpl_key}): {e}")

    # Collapse empty path segments when {season_episode} evaluates to "" on single films
    is_abs = rendered.startswith("/")
    rendered = _MULTI_SLASH_RE.sub("/", rendered).strip("/")
    if is_abs:
        rendered = "/" + rendered

    # Guard: in unified mode, if a multi-episode series template omits episode tokens, append SxxExx
    if (
        not split_mode
        and not is_single_film
        and "{season_episode}" not in tpl
        and "{episode" not in tpl
    ):
        rendered = f"{rendered}/S{s_int:02d}E{e_int:02d}"

    # Always preserve the original file extension (plus subtitle lang tag) automatically;
    # users no longer need to write {ext} in naming templates.
    has_ext_token = "{ext}" in tpl or "{raw_ext}" in tpl
    if not has_ext_token:
        suffix = f".{full_ext}"
        if not rendered.lower().endswith(suffix.lower()):
            rendered = f"{rendered}{suffix}"

    if rendered.startswith("/"):
        raise ValueError(f"命名模板不能生成绝对路径 ({tpl_key})")
    if not root_dir:
        raise ValueError(f"未配置目标媒体库目录: {root_key}")
    root_abs = os.path.abspath(root_dir)
    target_path = os.path.normpath(os.path.join(root_abs, rendered.lstrip("/")))
    if os.path.commonpath([root_abs, os.path.abspath(target_path)]) != root_abs:
        raise ValueError(f"命名模板生成的路径超出媒体库根目录 ({tpl_key})")
    root_real = os.path.realpath(root_abs)
    target_real = os.path.realpath(target_path)
    if os.path.commonpath([root_real, target_real]) != root_real:
        raise ValueError(f"命名模板生成的路径通过符号链接超出媒体库根目录 ({tpl_key})")
    return target_path


def build_template_previews(settings: dict[str, Any]) -> dict[str, str]:
    """Generate live preview paths for Movie/Anime Film, TV, Anime TV, and Anime OVA."""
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
