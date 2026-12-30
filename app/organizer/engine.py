# -*- coding: utf-8 -*-
"""Unified 3-in-1 library organizer: verify downloads then rename & move into library."""
from __future__ import annotations

import os
import errno
import shutil
import time
from typing import Any

from app.db import DataStore
from app.indexers.matcher import enrich_result
from app.indexers.base import TorrentResult
from app.organizer.parser import (
    extract_season_episode,
    has_incomplete_files,
    scan_media_source,
    verify_media_container_integrity,
)
from app.organizer.templates import (
    render_target_path,
    resolve_existing_series_dir,
    select_root_and_template,
)


STABILITY_WAIT_SEC = 1.5


class IncompleteSourceError(RuntimeError):
    pass


def _transfer_file(src: str, dst: str, *, mode: str = "move", overwrite: bool = False) -> str:
    """Transfer a verified downloaded file into the target media library.

    mode:
      - move: os.replace, cross-device fallback to atomic copy + unlink source
      - hardlink: os.link, fallback to atomic copy (source never modified/deleted)
      - copy: atomic copy via .part + os.replace (source never modified/deleted)
    """
    mode = str(mode or "move").strip().lower()
    if mode not in ("move", "hardlink", "copy"):
        raise ValueError(f"不支持的传输模式: {mode}")

    parent = os.path.dirname(dst)
    if parent:
        os.makedirs(parent, exist_ok=True)

    if os.path.exists(dst):
        try:
            if os.path.samefile(src, dst):
                return mode
        except OSError:
            pass
        if not overwrite:
            return "skipped_exists"

    part_path = f"{dst}.cinemahub.part"

    def _cleanup_part() -> None:
        try:
            if os.path.lexists(part_path):
                os.unlink(part_path)
        except OSError:
            pass

    if mode == "move":
        try:
            os.replace(src, dst)
            return "move"
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
            try:
                _cleanup_part()
                shutil.copy2(src, part_path)
                os.replace(part_path, dst)
                os.unlink(src)
                return "move"
            except Exception:
                _cleanup_part()
                raise

    if mode == "hardlink":
        if overwrite and os.path.exists(dst):
            try:
                _cleanup_part()
                os.link(src, part_path)
                os.replace(part_path, dst)
                return "hardlink"
            except OSError:
                _cleanup_part()
        else:
            try:
                os.link(src, dst)
                return "hardlink"
            except OSError:
                pass
        # Fallback: cross-filesystem or hardlink-unsupported FS -> atomic copy, never touch src
        try:
            _cleanup_part()
            shutil.copy2(src, part_path)
            os.replace(part_path, dst)
            return "copy"
        except Exception:
            _cleanup_part()
            raise

    # mode == "copy"
    try:
        _cleanup_part()
        shutil.copy2(src, part_path)
        os.replace(part_path, dst)
        return "copy"
    except Exception:
        _cleanup_part()
        raise


def _cleanup_empty_dirs(source_path: str, stop_root: str) -> None:
    """Remove empty directories left inside a dedicated task download folder after migration."""
    try:
        root_abs = os.path.abspath(stop_root)
        src_abs = os.path.abspath(source_path)
        if os.path.commonpath([root_abs, src_abs]) != root_abs or src_abs == root_abs:
            return
        if not os.path.isdir(src_abs):
            return
        for cur, _dirs, _files in os.walk(src_abs, topdown=False):
            try:
                os.rmdir(cur)
            except OSError:
                pass
    except Exception:
        pass


def _record_organize_log(
    store: Any,
    task_id: int,
    media_type: str,
    anime_kind: str,
    src_path: str,
    dst_path: str,
    mode: str,
    status: str,
    message: str = "",
    *,
    subscription_id: int = 0,
    season: int = 0,
    episode: int = 0,
) -> None:
    """Write an organize log with season metadata, falling back for legacy mock stores."""
    try:
        store.add_organize_log(
            task_id,
            media_type,
            anime_kind,
            src_path,
            dst_path,
            mode,
            status,
            message,
            subscription_id=subscription_id,
            season=season,
            episode=episode,
        )
    except TypeError:
        store.add_organize_log(
            task_id,
            media_type,
            anime_kind,
            src_path,
            dst_path,
            mode,
            status,
            message,
        )


def _wait_for_stable_videos(source_path: str, videos: list[Any]) -> None:
    before: dict[str, tuple[int, int]] = {}
    try:
        for vid in videos:
            st = os.stat(vid.abs_path)
            before[vid.abs_path] = (st.st_size, st.st_mtime_ns)
    except OSError as exc:
        raise IncompleteSourceError("视频文件仍在写入中，等待下轮轮询后再整理") from exc

    time.sleep(STABILITY_WAIT_SEC)

    for path, signature in before.items():
        try:
            st = os.stat(path)
        except OSError as exc:
            raise IncompleteSourceError("视频文件仍在写入中，等待下轮轮询后再整理") from exc
        if (st.st_size, st.st_mtime_ns) != signature:
            raise IncompleteSourceError("视频文件仍在写入中，等待下轮轮询后再整理")
    if has_incomplete_files(source_path):
        raise IncompleteSourceError("视频文件仍在写入中，等待下轮轮询后再整理")


class OrganizerEngine:
    """Single shared organizer for Movie/Anime Film, TV/Anime TV, and Anime OVA."""

    def __init__(self, store: DataStore, media_server: Any | None = None):
        self.store = store
        self.media_server = media_server

    def organize_task(
        self,
        task: dict[str, Any],
        source_path: str,
        *,
        mode: str = "move",
        check_stability: bool = True,
    ) -> dict[str, Any]:
        mode = str(mode or "move").strip().lower()
        if mode not in ("move", "hardlink", "copy"):
            raise ValueError(f"不支持的传输模式: {mode}")
        if not source_path or not os.path.exists(source_path):
            raise FileNotFoundError(f"待整理源路径不存在: {source_path}")
        incomplete = has_incomplete_files(source_path)
        if incomplete:
            raise IncompleteSourceError(f"源目录仍存在未完成下载文件: {', '.join(incomplete[:3])}")

        settings = self.store.get_settings()

        media_type = str(task.get("media_type") or "movie").lower()
        anime_kind = str(task.get("anime_kind") or ("tv" if media_type == "anime" else "")).lower()
        is_single_film = media_type == "movie" or (media_type == "anime" and anime_kind == "movie")
        overwrite = bool(settings.get("organize_overwrite", False))
        keep_subs = bool(settings.get("organize_keep_subtitles", True))
        raw_min_mb = settings.get("organize_min_video_mb")
        min_mb = 40 if raw_min_mb in (None, "") else int(raw_min_mb)
        parsed_meta = enrich_result(TorrentResult(title=str(task.get("torrent_name") or "")))
        t_res = parsed_meta.resolution
        t_codec = parsed_meta.codec
        t_sg = parsed_meta.subgroup

        videos, subtitles = scan_media_source(
            source_path,
            min_video_mb=min_mb,
            keep_subtitles=keep_subs,
            allow_ova_names=(anime_kind == "ova"),
        )
        if not videos:
            raise ValueError(f"源目录内未找到大于 {min_mb} MB 的有效视频文件")
        if check_stability and STABILITY_WAIT_SEC > 0:
            _wait_for_stable_videos(source_path, videos)

        existing_series_dir = ""
        if not is_single_film:
            split_mode = bool(settings.get("split_naming_templates", False))
            root_key, _tpl_key = select_root_and_template(
                media_type,
                anime_kind,
                split_naming_templates=split_mode,
            )
            root_dir = str(settings.get(root_key) or "").strip()
            existing_series_dir = resolve_existing_series_dir(
                root_dir,
                original_title=str(task.get("original_title") or ""),
                title=str(task.get("title") or ""),
                year=str(task.get("year") or ""),
                tmdb_id=str(task.get("tmdb_id") or ""),
                bgm_id=str(task.get("bgm_id") or ""),
                media_server=self.media_server,
            )

        organized_files: list[dict[str, Any]] = []
        unmatched: list[str] = []

        if is_single_film:
            main_video = max(videos, key=lambda v: v.size_bytes)
            ok, reason = verify_media_container_integrity(main_video.abs_path)
            if not ok:
                raise ValueError(
                    f"视频文件完整性校验失败 ({os.path.basename(main_video.abs_path)}): {reason}"
                )
            dst = render_target_path(
                settings,
                media_type=media_type,
                anime_kind=anime_kind,
                title=task.get("title") or "",
                original_title=task.get("original_title") or "",
                year=task.get("year") or "",
                ext=main_video.ext,
                resolution=t_res,
                codec=t_codec,
                subgroup=t_sg,
                tmdb_id=task.get("tmdb_id") or "",
                bgm_id=task.get("bgm_id") or "",
            )
            eff = _transfer_file(main_video.abs_path, dst, mode=mode, overwrite=overwrite)
            _record_organize_log(
                self.store,
                task["id"],
                media_type,
                anime_kind,
                main_video.abs_path,
                dst,
                eff,
                "ok",
                "单部影片迁移入库",
                subscription_id=int(task.get("subscription_id") or 0),
                season=0,
                episode=1,
            )
            organized_files.append({"src": main_video.abs_path, "dst": dst, "mode": eff, "type": "video"})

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
                    resolution=t_res,
                    codec=t_codec,
                    subgroup=t_sg,
                    tmdb_id=task.get("tmdb_id") or "",
                    bgm_id=task.get("bgm_id") or "",
                )
                if sub_dst in used_sub_dsts:
                    continue
                used_sub_dsts.add(sub_dst)
                seff = _transfer_file(sub.abs_path, sub_dst, mode=mode, overwrite=overwrite)
                organized_files.append({"src": sub.abs_path, "dst": sub_dst, "mode": seff, "type": "subtitle"})
        else:
            default_season = int(task.get("season") or 1)
            default_ep = int(task.get("episode") or 0)
            ep_offset = int(task.get("episode_offset") or 0)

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
                ok, reason = verify_media_container_integrity(vid.abs_path)
                if not ok:
                    raise ValueError(
                        f"视频文件完整性校验失败 ({os.path.basename(vid.abs_path)}): {reason}"
                    )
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
                    resolution=t_res,
                    codec=t_codec,
                    subgroup=t_sg,
                    tmdb_id=task.get("tmdb_id") or "",
                    bgm_id=task.get("bgm_id") or "",
                    existing_series_dir=existing_series_dir,
                )
                eff = _transfer_file(vid.abs_path, dst, mode=mode, overwrite=overwrite)
                _record_organize_log(
                    self.store,
                    task["id"],
                    media_type,
                    eff_kind,
                    vid.abs_path,
                    dst,
                    eff,
                    "ok",
                    f"S{s_num:02d}E{ep_num:02d}",
                    subscription_id=int(task.get("subscription_id") or 0),
                    season=int(s_num),
                    episode=int(ep_num),
                )
                organized_files.append({"src": vid.abs_path, "dst": dst, "mode": eff, "type": "video", "season": s_num, "episode": ep_num})
                vstem = os.path.splitext(os.path.basename(vid.abs_path))[0].lower()
                video_stem_map[vstem] = (s_num, ep_num, eff_kind)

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
                    resolution=t_res,
                    codec=t_codec,
                    subgroup=t_sg,
                    tmdb_id=task.get("tmdb_id") or "",
                    bgm_id=task.get("bgm_id") or "",
                    existing_series_dir=existing_series_dir,
                )
                seff = _transfer_file(sub.abs_path, sub_dst, mode=mode, overwrite=overwrite)
                organized_files.append({"src": sub.abs_path, "dst": sub_dst, "mode": seff, "type": "subtitle"})

        if mode == "move" and organized_files and not unmatched:
            _cleanup_empty_dirs(source_path, str(settings.get("qb_save_root") or "/DOWNLOADS"))

        target_summary = organized_files[0]["dst"] if organized_files else ""
        if organized_files and len(organized_files) > 1:
            target_summary = os.path.dirname(organized_files[0]["dst"])

        return {
            "ok": bool(organized_files) and not unmatched,
            "partial": bool(organized_files) and bool(unmatched),
            "files": organized_files,
            "unmatched": unmatched,
            "target_path": target_summary,
            "transfer_mode": mode,
        }
