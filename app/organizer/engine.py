# -*- coding: utf-8 -*-
"""Unified 3-in-1 library organizer: verify downloads, apply BD extra policies, move into library, and safely clean source."""
from __future__ import annotations

import errno
import os
import re
import shutil
import time
from typing import Any

from app.db import DataStore
from app.indexers.base import TorrentResult
from app.indexers.matcher import enrich_result
from app.organizer.parser import (
    MEDIA_ROLE_EXTRA,
    MEDIA_ROLE_MAIN,
    MEDIA_ROLE_SPECIAL,
    extract_season_episode,
    has_incomplete_files,
    scan_bd_source,
    verify_media_container_integrity,
)
from app.organizer.templates import (
    render_target_path,
    resolve_existing_series_dir,
    sanitize_segment,
    select_root_and_template,
)

STABILITY_WAIT_SEC = 1.5
_SEASON_DIR_RE = re.compile(r"^(?:Season\s*\d+|S\d+|Specials?)$", re.I)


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


def _is_within_sandbox(real_target: str, real_root: str) -> bool:
    if not real_target or not real_root:
        return False
    try:
        return os.path.commonpath([real_target, real_root]) == real_root and real_target != real_root
    except ValueError:
        return False


def _prune_empty_dirs(start_path: str, real_root: str) -> int:
    """Remove empty subdirectories inside start_path and empty parent directories up to real_root."""
    removed = 0
    try:
        real_start = os.path.realpath(start_path)
        if os.path.isdir(real_start) and _is_within_sandbox(real_start, real_root):
            for cur, _dirs, _files in os.walk(real_start, topdown=False):
                try:
                    os.rmdir(cur)
                    removed += 1
                except OSError:
                    pass
        cur = os.path.dirname(real_start)
        while cur and _is_within_sandbox(cur, real_root):
            try:
                os.rmdir(cur)
                removed += 1
                cur = os.path.dirname(cur)
            except OSError:
                break
    except Exception:
        pass
    return removed


def _cleanup_empty_dirs(source_path: str, stop_root: str) -> None:
    """Backward-compatible wrapper to prune empty directories inside stop_root."""
    _prune_empty_dirs(source_path, os.path.realpath(stop_root))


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


def _resolve_series_root(
    settings: dict[str, Any],
    *,
    media_type: str,
    anime_kind: str,
    task: dict[str, Any],
    default_season: int,
    t_res: str,
    t_codec: str,
    t_sg: str,
    existing_series_dir: str,
) -> str:
    probe_kind = "tv" if (media_type == "anime" and anime_kind == "ova") else anime_kind
    probe = render_target_path(
        settings,
        media_type=media_type,
        anime_kind=probe_kind,
        title=task.get("title") or "",
        original_title=task.get("original_title") or "",
        year=task.get("year") or "",
        season=default_season,
        episode=1,
        ext="mkv",
        resolution=t_res,
        codec=t_codec,
        subgroup=t_sg,
        tmdb_id=task.get("tmdb_id") or "",
        bgm_id=task.get("bgm_id") or "",
        existing_series_dir=existing_series_dir,
    )
    parent = os.path.dirname(probe)
    if _SEASON_DIR_RE.match(os.path.basename(parent)):
        return os.path.dirname(parent)
    return parent


def _unique_asset_dst(base_dir: str, abs_src: str, used_paths: set[str], *, override_stem: str = "", override_ext: str = "") -> tuple[str, str]:
    orig_name = os.path.basename(abs_src)
    orig_stem, orig_ext = os.path.splitext(orig_name)
    stem = override_stem or orig_stem or "asset"
    ext = override_ext or orig_ext
    candidate = os.path.normpath(os.path.join(base_dir, f"{stem}{ext}"))
    if candidate.lower() not in used_paths:
        used_paths.add(candidate.lower())
        return candidate, stem

    parent_hint = sanitize_segment(os.path.basename(os.path.dirname(abs_src)))
    if parent_hint and parent_hint != "UNTITLED" and not override_stem:
        prefixed_stem = f"{parent_hint}_{stem}"
        candidate = os.path.normpath(os.path.join(base_dir, f"{prefixed_stem}{ext}"))
        if candidate.lower() not in used_paths:
            used_paths.add(candidate.lower())
            return candidate, prefixed_stem

    idx = 2
    while True:
        numbered_stem = f"{stem}_{idx}"
        candidate = os.path.normpath(os.path.join(base_dir, f"{numbered_stem}{ext}"))
        if candidate.lower() not in used_paths:
            used_paths.add(candidate.lower())
            return candidate, numbered_stem
        idx += 1


def _select_theme_music(theme_items: list[Any]) -> tuple[list[Any], list[Any]]:
    """Prioritize OP/Opening/Theme/ED tracks; return (selected, skipped)."""
    if not theme_items:
        return [], []

    def _priority(item: Any) -> tuple[int, str]:
        name_l = os.path.basename(item.rel_path).lower()
        kind = str(getattr(item, "extra_kind", "") or "").lower()
        if kind == "op" or "opening" in name_l:
            return (0, item.rel_path)
        if "theme" in name_l:
            return (1, item.rel_path)
        if kind == "ed" or "ending" in name_l:
            return (2, item.rel_path)
        return (3, item.rel_path)

    ranked = sorted(theme_items, key=_priority)
    tagged = [item for item in ranked if _priority(item)[0] <= 2]
    if tagged:
        selected_ids = {id(item) for item in tagged}
        skipped = [item for item in ranked if id(item) not in selected_ids]
        return tagged, skipped
    return [ranked[0]], ranked[1:]


class OrganizerEngine:
    """Single shared organizer for Movie/Anime Film, TV/Anime TV, and Anime OVA."""

    def __init__(self, store: DataStore, media_server: Any | None = None):
        self.store = store
        self.media_server = media_server

    def verify_target_files(self, organized_files: list[dict[str, Any]]) -> tuple[bool, str]:
        """Guardrail #2: verify every organized target file exists on disk and is non-empty."""
        for entry in organized_files:
            dst = str(entry.get("dst") or "").strip()
            if not dst or not os.path.exists(dst):
                return False, dst or "(空目标路径)"
            try:
                if os.path.getsize(dst) <= 0:
                    return False, dst
            except OSError:
                return False, dst
        return True, ""

    def cleanup_organized_source(
        self,
        task: dict[str, Any],
        source_path: str,
        organize_result: dict[str, Any],
        *,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute C1 6-guardrail download directory cleanup after successful move organization."""
        st = settings or self.store.get_settings()
        task_id = int(task.get("id") or 0)
        media_type = str(task.get("media_type") or "movie")
        anime_kind = str(task.get("anime_kind") or "")
        target_path = str(organize_result.get("target_path") or "")

        # Guardrail 1: only move + organized + >=1 file + 0 unmatched
        mode = str(organize_result.get("transfer_mode") or task.get("organize_mode") or "move").strip().lower()
        organized_ok = bool(organize_result.get("ok"))
        files = organize_result.get("files") or []
        unmatched = organize_result.get("unmatched") or []
        if not (mode == "move" and organized_ok and len(files) > 0 and len(unmatched) == 0):
            return {
                "cleaned": False,
                "reason": "guardrail_1_not_eligible",
                "files_removed": 0,
                "bytes_freed": 0,
                "empty_dirs_removed": 0,
                "downgraded_empty_only": False,
            }

        # Guardrail 2: verify every target file exists and has size > 0
        ok_dst, bad_dst = self.verify_target_files(files)
        if not ok_dst:
            _record_organize_log(
                self.store,
                task_id,
                media_type,
                anime_kind,
                source_path,
                bad_dst,
                "cleanup",
                "warn",
                f"落盘二次复核失败，放弃清理下载目录: {bad_dst}",
            )
            return {
                "cleaned": False,
                "reason": "guardrail_2_dst_verify_failed",
                "files_removed": 0,
                "bytes_freed": 0,
                "empty_dirs_removed": 0,
                "downgraded_empty_only": False,
            }

        # Guardrail 4: strict path sandbox inside qb_save_root
        qb_save_root = str(st.get("qb_save_root") or "/DOWNLOADS")
        real_src = os.path.realpath(source_path)
        real_root = os.path.realpath(qb_save_root)
        if not _is_within_sandbox(real_src, real_root):
            _record_organize_log(
                self.store,
                task_id,
                media_type,
                anime_kind,
                real_src,
                target_path,
                "cleanup",
                "warn",
                f"源路径超出安全沙箱范围，已拦截清理: {real_src}",
            )
            return {
                "cleaned": False,
                "reason": "guardrail_4_outside_sandbox",
                "files_removed": 0,
                "bytes_freed": 0,
                "empty_dirs_removed": 0,
                "downgraded_empty_only": False,
            }

        # Guardrail 5: cross-task shared directory collision check
        has_collision = False
        try:
            if hasattr(self.store, "list_non_final_tasks"):
                other_tasks = self.store.list_non_final_tasks()
            elif hasattr(self.store, "list_tasks"):
                other_tasks = [
                    t for t in self.store.list_tasks(limit=1000)
                    if str(t.get("status") or "").lower() not in ("organized", "deleted")
                ]
            else:
                other_tasks = []
            for other in other_tasks:
                if int(other.get("id") or 0) == task_id:
                    continue
                if str(other.get("status") or "").lower() in ("organized", "deleted"):
                    continue
                other_sp = str(other.get("save_path") or "").strip()
                if not other_sp:
                    continue
                real_other = os.path.realpath(other_sp)
                try:
                    common = os.path.commonpath([real_src, real_other])
                except ValueError:
                    continue
                if common == real_src or common == real_other:
                    has_collision = True
                    break
        except Exception:
            # Conservative: if collision query fails unexpectedly, downgrade to empty-dirs only
            has_collision = True

        # Guardrail 6: execute cleanup inside try/except so errors never roll back organized state
        try:
            if has_collision:
                empty_dirs_removed = _prune_empty_dirs(real_src, real_root)
                _record_organize_log(
                    self.store,
                    task_id,
                    media_type,
                    anime_kind,
                    real_src,
                    target_path,
                    "cleanup",
                    "warn",
                    f"检测到跨任务共享目录碰撞，已降级为仅清理空目录: {real_src} (清理空目录 {empty_dirs_removed} 个)",
                )
                return {
                    "cleaned": True,
                    "reason": "guardrail_5_collision_empty_only",
                    "files_removed": 0,
                    "bytes_freed": 0,
                    "empty_dirs_removed": empty_dirs_removed,
                    "downgraded_empty_only": True,
                }

            files_removed = 0
            bytes_freed = 0
            if os.path.isfile(real_src) or os.path.islink(real_src):
                try:
                    if not os.path.islink(real_src):
                        bytes_freed = os.path.getsize(real_src)
                except OSError:
                    bytes_freed = 0
                os.unlink(real_src)
                files_removed = 1
                empty_dirs_removed = _prune_empty_dirs(os.path.dirname(real_src), real_root)
            elif os.path.isdir(real_src):
                for root_d, _dirs, filenames in os.walk(real_src):
                    for fn in filenames:
                        fp = os.path.join(root_d, fn)
                        files_removed += 1
                        try:
                            if not os.path.islink(fp):
                                bytes_freed += os.path.getsize(fp)
                        except OSError:
                            pass
                shutil.rmtree(real_src)
                empty_dirs_removed = _prune_empty_dirs(os.path.dirname(real_src), real_root)
            else:
                empty_dirs_removed = _prune_empty_dirs(os.path.dirname(real_src), real_root)

            _record_organize_log(
                self.store,
                task_id,
                media_type,
                anime_kind,
                real_src,
                target_path,
                "cleanup",
                "ok",
                f"已清理下载目录残留: 释放 {files_removed} 个文件 ({bytes_freed} 字节), 清理空目录 {empty_dirs_removed} 个",
            )
            return {
                "cleaned": True,
                "reason": "ok",
                "files_removed": files_removed,
                "bytes_freed": bytes_freed,
                "empty_dirs_removed": empty_dirs_removed,
                "downgraded_empty_only": False,
            }
        except Exception as exc:
            _record_organize_log(
                self.store,
                task_id,
                media_type,
                anime_kind,
                real_src,
                target_path,
                "cleanup",
                "error",
                f"清理下载目录失败（已保留入库结果）: {str(exc)[:300]}",
            )
            return {
                "cleaned": False,
                "reason": f"guardrail_6_error: {exc}",
                "files_removed": 0,
                "bytes_freed": 0,
                "empty_dirs_removed": 0,
                "downgraded_empty_only": False,
            }

    def organize_task(
        self,
        task: dict[str, Any],
        source_path: str,
        *,
        mode: str = "move",
        check_stability: bool = True,
        cleanup_source: bool = True,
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
        min_bytes = max(0, min_mb) * 1024 * 1024

        bd_special_policy = str(settings.get("bd_special_policy") or "season00").strip().lower()
        if bd_special_policy not in ("season00", "ignore"):
            bd_special_policy = "season00"
        bd_extra_policy = str(settings.get("bd_extra_policy") or "ignore").strip().lower()
        if bd_extra_policy not in ("ignore", "extras"):
            bd_extra_policy = "ignore"
        bd_theme_music_policy = str(settings.get("bd_theme_music_policy") or "ignore").strip().lower()
        if bd_theme_music_policy not in ("ignore", "theme_music"):
            bd_theme_music_policy = "ignore"

        parsed_meta = enrich_result(TorrentResult(title=str(task.get("torrent_name") or "")))
        t_res = parsed_meta.resolution
        t_codec = parsed_meta.codec
        t_sg = parsed_meta.subgroup

        bd_assets = scan_bd_source(
            source_path,
            min_video_mb=0,
            keep_subtitles=keep_subs,
        )
        main_videos = [v for v in bd_assets["main"] if v.size_bytes >= min_bytes]
        special_videos = list(bd_assets["special"])
        extra_videos = list(bd_assets["extra"])
        subtitles = list(bd_assets["subtitles"])
        theme_music_items = list(bd_assets["theme_music"])
        side_asset_items = list(bd_assets["side_assets"])

        # Main-feature safety fallback: standalone OVA/OAD task where main is empty and special is non-empty
        use_special_as_primary = False
        if not main_videos:
            valid_special = [v for v in special_videos if v.size_bytes >= min_bytes]
            if valid_special:
                use_special_as_primary = True
                special_videos = valid_special
            else:
                raise ValueError(f"源目录内未找到大于 {min_mb} MB 的有效视频文件")

        stability_targets = list(special_videos if use_special_as_primary else main_videos)
        if not is_single_film and not use_special_as_primary and bd_special_policy == "season00":
            stability_targets.extend(special_videos)
        if check_stability and STABILITY_WAIT_SEC > 0 and stability_targets:
            _wait_for_stable_videos(source_path, stability_targets)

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
        ignored_extras_items: list[str] = []
        ignored_side_assets_items: list[str] = [s.rel_path for s in side_asset_items]
        archived_extras_count = 0
        archived_theme_count = 0

        if is_single_film:
            film_candidates = main_videos or special_videos
            main_video = max(film_candidates, key=lambda v: v.size_bytes)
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
                if sub.role == MEDIA_ROLE_EXTRA:
                    continue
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

            for ex in extra_videos:
                ignored_extras_items.append(ex.rel_path)
            for tm in theme_music_items:
                ignored_extras_items.append(tm.rel_path)
        else:
            default_season = int(task.get("season") or 1)
            default_ep = int(task.get("episode") or 0)
            ep_offset = int(task.get("episode_offset") or 0)
            series_root = _resolve_series_root(
                settings,
                media_type=media_type,
                anime_kind=anime_kind,
                task=task,
                default_season=default_season,
                t_res=t_res,
                t_codec=t_codec,
                t_sg=t_sg,
                existing_series_dir=existing_series_dir,
            )

            video_stem_map: dict[str, tuple[int, int, str, str]] = {}
            primary_videos = special_videos if use_special_as_primary else main_videos

            for vid in primary_videos:
                s_num, ep_num, is_ova_file = extract_season_episode(
                    vid.abs_path,
                    default_season=default_season,
                    episode_offset=ep_offset,
                )
                if ep_num is None:
                    if len(primary_videos) == 1 and default_ep > 0:
                        s_num, ep_num = default_season, default_ep
                    else:
                        unmatched.append(vid.rel_path)
                        continue
                eff_kind = "ova" if (media_type == "anime" and (anime_kind == "ova" or is_ova_file or use_special_as_primary)) else anime_kind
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
                video_stem_map[vstem] = (s_num, ep_num, eff_kind, dst)

            # Special videos (OVA/OAD/SP) when main videos exist
            special_stem_map: dict[str, tuple[int, str]] = {}
            special_organized = False
            if not use_special_as_primary and special_videos:
                if bd_special_policy == "ignore":
                    for sp in special_videos:
                        ignored_extras_items.append(sp.rel_path)
                else:
                    special_organized = True
                    season00_dir = os.path.normpath(os.path.join(series_root, "Season 00"))
                    used_s00_eps: set[int] = set()
                    next_s00_ep = 1
                    for sp in special_videos:
                        _, sp_ep, _ = extract_season_episode(
                            sp.abs_path,
                            default_season=0,
                            episode_offset=0,
                        )
                        if sp_ep is not None and sp_ep > 0 and sp_ep not in used_s00_eps:
                            chosen_ep = sp_ep
                        else:
                            while next_s00_ep in used_s00_eps:
                                next_s00_ep += 1
                            chosen_ep = next_s00_ep
                        used_s00_eps.add(chosen_ep)

                        ok, reason = verify_media_container_integrity(sp.abs_path)
                        if not ok:
                            raise ValueError(
                                f"特别篇视频完整性校验失败 ({os.path.basename(sp.abs_path)}): {reason}"
                            )
                        sp_dst = os.path.normpath(os.path.join(season00_dir, f"S00E{chosen_ep:02d}.{sp.ext}"))
                        eff = _transfer_file(sp.abs_path, sp_dst, mode=mode, overwrite=overwrite)
                        _record_organize_log(
                            self.store,
                            task["id"],
                            media_type,
                            "ova",
                            sp.abs_path,
                            sp_dst,
                            eff,
                            "ok",
                            f"S00E{chosen_ep:02d} (BD 特别篇)",
                            subscription_id=int(task.get("subscription_id") or 0),
                            season=0,
                            episode=int(chosen_ep),
                        )
                        organized_files.append({"src": sp.abs_path, "dst": sp_dst, "mode": eff, "type": "special", "season": 0, "episode": chosen_ep})
                        sstem = os.path.splitext(os.path.basename(sp.abs_path))[0].lower()
                        special_stem_map[sstem] = (chosen_ep, sp_dst)

            # Extra videos (OP/ED/NCOP/NCED/PV/CM/Menu/特典)
            extra_stem_map: dict[str, tuple[str, str]] = {}
            if extra_videos:
                if bd_extra_policy == "extras":
                    extras_dir = os.path.normpath(os.path.join(series_root, "extras"))
                    used_extra_dsts: set[str] = set()
                    for ex in extra_videos:
                        ex_dst, chosen_stem = _unique_asset_dst(extras_dir, ex.abs_path, used_extra_dsts)
                        eff = _transfer_file(ex.abs_path, ex_dst, mode=mode, overwrite=overwrite)
                        organized_files.append({"src": ex.abs_path, "dst": ex_dst, "mode": eff, "type": "extra"})
                        archived_extras_count += 1
                        ex_orig_stem = os.path.splitext(os.path.basename(ex.abs_path))[0].lower()
                        extra_stem_map[ex_orig_stem] = (extras_dir, chosen_stem)
                else:
                    for ex in extra_videos:
                        ignored_extras_items.append(ex.rel_path)

            # Theme music (CDs/OP/ED/Theme)
            if theme_music_items:
                if bd_theme_music_policy == "theme_music":
                    selected_themes, skipped_themes = _select_theme_music(theme_music_items)
                    theme_dir = os.path.normpath(os.path.join(series_root, "theme-music"))
                    used_theme_dsts: set[str] = set()
                    for tm in selected_themes:
                        tm_dst, _ = _unique_asset_dst(theme_dir, tm.abs_path, used_theme_dsts)
                        eff = _transfer_file(tm.abs_path, tm_dst, mode=mode, overwrite=overwrite)
                        organized_files.append({"src": tm.abs_path, "dst": tm_dst, "mode": eff, "type": "theme_music"})
                        archived_theme_count += 1
                    for tm in skipped_themes:
                        ignored_extras_items.append(tm.rel_path)
                else:
                    for tm in theme_music_items:
                        ignored_extras_items.append(tm.rel_path)

            # Subtitles (route by role: main -> video_stem_map, special -> special_stem_map, extra -> extra_stem_map)
            for sub in subtitles:
                sub_base = os.path.splitext(os.path.basename(sub.abs_path))[0].lower()

                if sub.role == MEDIA_ROLE_EXTRA:
                    if bd_extra_policy != "extras":
                        continue
                    matched_ex = None
                    for estem, emeta in extra_stem_map.items():
                        if sub_base == estem or sub_base.startswith(estem + "."):
                            matched_ex = emeta
                            break
                    if matched_ex is None:
                        continue
                    extras_dir, chosen_stem = matched_ex
                    lang_part = f".{sub.lang_tag}" if sub.lang_tag else ""
                    sub_dst = os.path.normpath(os.path.join(extras_dir, f"{chosen_stem}{lang_part}.{sub.ext}"))
                    seff = _transfer_file(sub.abs_path, sub_dst, mode=mode, overwrite=overwrite)
                    organized_files.append({"src": sub.abs_path, "dst": sub_dst, "mode": seff, "type": "subtitle"})
                    continue

                if sub.role == MEDIA_ROLE_SPECIAL and not use_special_as_primary:
                    if not special_organized:
                        continue
                    matched_sp = None
                    for sstem, sp_meta in special_stem_map.items():
                        if sub_base == sstem or sub_base.startswith(sstem + "."):
                            matched_sp = sp_meta
                            break
                    if matched_sp is None:
                        continue
                    chosen_ep, sp_dst = matched_sp
                    lang_part = f".{sub.lang_tag}" if sub.lang_tag else ""
                    sub_dst = os.path.normpath(os.path.join(os.path.dirname(sp_dst), f"S00E{chosen_ep:02d}{lang_part}.{sub.ext}"))
                    seff = _transfer_file(sub.abs_path, sub_dst, mode=mode, overwrite=overwrite)
                    organized_files.append({"src": sub.abs_path, "dst": sub_dst, "mode": seff, "type": "subtitle"})
                    continue

                # Main / fallback primary subtitle
                matched_meta = None
                for vstem, meta in video_stem_map.items():
                    if sub_base == vstem or sub_base.startswith(vstem + "."):
                        matched_meta = meta
                        break
                if matched_meta is None and sub.role == MEDIA_ROLE_MAIN:
                    s_num, ep_num, is_ova_file = extract_season_episode(
                        sub.abs_path,
                        default_season=default_season,
                        episode_offset=ep_offset,
                    )
                    if ep_num is not None:
                        eff_kind = "ova" if (media_type == "anime" and (anime_kind == "ova" or is_ova_file or use_special_as_primary)) else anime_kind
                        matched_meta = (0 if eff_kind == "ova" else s_num, ep_num, eff_kind, "")
                if matched_meta is None:
                    continue
                s_num, ep_num, eff_kind, _ = matched_meta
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

        target_summary = organized_files[0]["dst"] if organized_files else ""
        if organized_files and len(organized_files) > 1:
            target_summary = os.path.dirname(organized_files[0]["dst"])

        # Log BD extra matrix summary when extras/side-assets were handled
        summary_parts: list[str] = []
        if ignored_extras_items:
            summary_parts.append(f"已忽略 BD 特典 {len(ignored_extras_items)} 个")
        if archived_extras_count > 0:
            summary_parts.append(f"已归档特典 {archived_extras_count} 个至 extras/")
        if archived_theme_count > 0:
            summary_parts.append(f"已归档主题曲 {archived_theme_count} 个至 theme-music/")
        if ignored_side_assets_items:
            summary_parts.append(f"已跳过附属文件 {len(ignored_side_assets_items)} 个")
        if summary_parts:
            _record_organize_log(
                self.store,
                task["id"],
                media_type,
                anime_kind,
                source_path,
                target_summary,
                mode,
                "ok",
                "；".join(summary_parts),
                subscription_id=0,
                season=0,
                episode=0,
            )

        res: dict[str, Any] = {
            "ok": bool(organized_files) and not unmatched,
            "partial": bool(organized_files) and bool(unmatched),
            "files": organized_files,
            "unmatched": unmatched,
            "target_path": target_summary,
            "transfer_mode": mode,
            "ignored_extras": {
                "count": len(ignored_extras_items),
                "items": ignored_extras_items,
            },
            "ignored_side_assets": {
                "count": len(ignored_side_assets_items),
                "items": ignored_side_assets_items,
            },
            "cleaned_source": False,
        }

        if cleanup_source:
            cleanup_info = self.cleanup_organized_source(task, source_path, res, settings=settings)
            res["cleaned_source"] = bool(cleanup_info.get("cleaned", False))
            res["cleanup"] = cleanup_info

        return res
