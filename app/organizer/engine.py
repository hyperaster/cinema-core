# -*- coding: utf-8 -*-
"""Unified 3-in-1 library organizer executing hardlink / move / copy for Movie, TV, and Anime."""
from __future__ import annotations

import errno
import os
import shutil
from typing import Any

from app.db import DataStore
from app.organizer.parser import ParsedMediaFile, extract_season_episode, scan_media_source
from app.organizer.templates import render_target_path


def _transfer_file(src: str, dst: str, mode: str, *, fallback_copy: bool = True, overwrite: bool = False) -> str:
    """Execute file transfer and return actual effective mode used."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        if os.path.samefile(src, dst):
            return mode
        if not overwrite:
            return "skipped_exists"
        os.remove(dst)

    if mode == "hardlink":
        try:
            os.link(src, dst)
            return "hardlink"
        except OSError as e:
            if e.errno in (errno.EXDEV, errno.EPERM, errno.EACCES, errno.EMLINK) and fallback_copy:
                shutil.copy2(src, dst)
                return "copy_fallback"
            raise
    if mode == "move":
        shutil.move(src, dst)
        return "move"
    shutil.copy2(src, dst)
    return "copy"


class OrganizerEngine:
    """Single shared organizer for movie, tv, anime_tv, anime_movie, and anime_ova."""

    def __init__(self, store: DataStore):
        self.store = store

    def organize_task(self, task: dict[str, Any], source_path: str) -> dict[str, Any]:
        settings = self.store.get_settings()
        if not source_path or not os.path.exists(source_path):
            raise FileNotFoundError(f"待整理源路径不存在: {source_path}")

        media_type = str(task.get("media_type") or "movie").lower()
        anime_kind = str(task.get("anime_kind") or ("tv" if media_type == "anime" else "")).lower()
        is_single_film = media_type == "movie" or (media_type == "anime" and anime_kind == "movie")
        mode = str(task.get("organize_mode") or settings.get("organize_mode") or "hardlink").lower()
        fallback_copy = bool(settings.get("organize_fallback_copy", True))
        overwrite = bool(settings.get("organize_overwrite", False))
        keep_subs = bool(settings.get("organize_keep_subtitles", True))
        min_mb = int(settings.get("organize_min_video_mb") or 40)

        videos, subtitles = scan_media_source(
            source_path,
            min_video_mb=min_mb,
            keep_subtitles=keep_subs,
            allow_ova_names=(anime_kind == "ova"),
        )
        if not videos:
            raise ValueError(f"源目录内未找到大于 {min_mb} MB 的有效视频文件")

        organized_files: list[dict[str, Any]] = []
        unmatched: list[str] = []

        if is_single_film:
            # Pick the largest video file as the main feature
            main_video = max(videos, key=lambda v: v.size_bytes)
            dst = render_target_path(
                settings,
                media_type=media_type,
                anime_kind=anime_kind,
                title=task.get("title") or "",
                original_title=task.get("original_title") or "",
                year=task.get("year") or "",
                ext=main_video.ext,
                tmdb_id=task.get("tmdb_id") or "",
                bgm_id=task.get("bgm_id") or "",
            )
            eff = _transfer_file(main_video.abs_path, dst, mode, fallback_copy=fallback_copy, overwrite=overwrite)
            self.store.add_organize_log(task["id"], media_type, anime_kind, main_video.abs_path, dst, eff, "ok", "单部影片入库")
            organized_files.append({"src": main_video.abs_path, "dst": dst, "mode": eff, "type": "video"})

            # Transfer matching external subtitles alongside film
            used_sub_dsts: set[str] = set()
            for idx, sub in enumerate(subtitles):
                lang = sub.lang_tag or ("" if idx == 0 else f"sub{idx}")
                sub_dst = render_target_path(
                    settings,
                    media_type=media_type,
                    anime_kind=anime_kind,
                    title=task.get("title") or "",
                    original_title=task.get("original_title") or "",
                    year=task.get("year") or "",
                    ext=sub.ext,
                    lang=lang,
                    tmdb_id=task.get("tmdb_id") or "",
                    bgm_id=task.get("bgm_id") or "",
                )
                if sub_dst in used_sub_dsts:
                    continue
                used_sub_dsts.add(sub_dst)
                seff = _transfer_file(sub.abs_path, sub_dst, mode, fallback_copy=fallback_copy, overwrite=overwrite)
                organized_files.append({"src": sub.abs_path, "dst": sub_dst, "mode": seff, "type": "subtitle"})
        else:
            default_season = int(task.get("season") or 1)
            default_ep = int(task.get("episode") or 0)
            ep_offset = int(task.get("episode_offset") or 0)

            # Map video stem -> (season, ep, kind) for accurate subtitle pairing
            video_stem_map: dict[str, tuple[int, int, str]] = {}

            for vid in videos:
                s_num, ep_num, is_ova_file = extract_season_episode(
                    vid.abs_path,
                    default_season=default_season,
                    episode_offset=ep_offset,
                )
                if ep_num is None:
                    if len(videos) == 1 and default_ep > 0:
                        s_num, ep_num = default_season, default_ep
                    else:
                        unmatched.append(vid.rel_path)
                        continue
                eff_kind = "ova" if (media_type == "anime" and (anime_kind == "ova" or is_ova_file)) else anime_kind
                if eff_kind == "ova":
                    s_num = 0
                dst = render_target_path(
                    settings,
                    media_type=media_type,
                    anime_kind=eff_kind,
                    title=task.get("title") or "",
                    original_title=task.get("original_title") or "",
                    year=task.get("year") or "",
                    season=s_num,
                    episode=ep_num,
                    ext=vid.ext,
                    tmdb_id=task.get("tmdb_id") or "",
                    bgm_id=task.get("bgm_id") or "",
                )
                eff = _transfer_file(vid.abs_path, dst, mode, fallback_copy=fallback_copy, overwrite=overwrite)
                self.store.add_organize_log(
                    task["id"], media_type, eff_kind, vid.abs_path, dst, eff, "ok", f"S{s_num:02d}E{ep_num:02d}"
                )
                organized_files.append({"src": vid.abs_path, "dst": dst, "mode": eff, "type": "video", "season": s_num, "episode": ep_num})
                vstem = os.path.splitext(os.path.basename(vid.abs_path))[0].lower()
                video_stem_map[vstem] = (s_num, ep_num, eff_kind)

            # Match external subtitles to episodes
            for sub in subtitles:
                sub_base = os.path.splitext(os.path.basename(sub.abs_path))[0].lower()
                matched_meta = None
                for vstem, meta in video_stem_map.items():
                    if sub_base == vstem or sub_base.startswith(vstem + "."):
                        matched_meta = meta
                        break
                if matched_meta is None:
                    s_num, ep_num, is_ova_file = extract_season_episode(
                        sub.abs_path,
                        default_season=default_season,
                        episode_offset=ep_offset,
                    )
                    if ep_num is not None:
                        eff_kind = "ova" if (media_type == "anime" and (anime_kind == "ova" or is_ova_file)) else anime_kind
                        matched_meta = (0 if eff_kind == "ova" else s_num, ep_num, eff_kind)
                if matched_meta is None:
                    continue
                s_num, ep_num, eff_kind = matched_meta
                sub_dst = render_target_path(
                    settings,
                    media_type=media_type,
                    anime_kind=eff_kind,
                    title=task.get("title") or "",
                    original_title=task.get("original_title") or "",
                    year=task.get("year") or "",
                    season=s_num,
                    episode=ep_num,
                    ext=sub.ext,
                    lang=sub.lang_tag,
                    tmdb_id=task.get("tmdb_id") or "",
                    bgm_id=task.get("bgm_id") or "",
                )
                seff = _transfer_file(sub.abs_path, sub_dst, mode, fallback_copy=fallback_copy, overwrite=overwrite)
                organized_files.append({"src": sub.abs_path, "dst": sub_dst, "mode": seff, "type": "subtitle"})

        target_summary = organized_files[0]["dst"] if organized_files else ""
        if organized_files and len(organized_files) > 1:
            target_summary = os.path.dirname(organized_files[0]["dst"])

        return {
            "ok": bool(organized_files) and not unmatched,
            "partial": bool(organized_files) and bool(unmatched),
            "files": organized_files,
            "unmatched": unmatched,
            "target_path": target_summary,
        }
