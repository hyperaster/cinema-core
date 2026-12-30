# -*- coding: utf-8 -*-
"""Media channel discovery, detail, calendar, KPI summary, and bound download/organize task APIs."""
from __future__ import annotations

import re
import time
from typing import Any

from app.db import DataStore
from app.mediaserver.emby import MediaServerClient, MediaServerError
from app.services.discover_service import DiscoverService
from app.services.task_service import TaskService, resolve_channel_tags

_ITEM_ID_RE = re.compile(r"^[0-9]{1,18}$")


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def handle_media(
    method: str,
    path: str,
    query: dict[str, str],
    body: dict[str, Any],
    store: DataStore,
    discover: DiscoverService,
    tasks: TaskService,
    media_server: MediaServerClient | None = None,
) -> tuple[int, dict[str, Any]]:
    # Channel KPI summary: GET /api/media/<movie|tv|anime>/summary
    parts = [p for p in path.split("/") if p]

    if len(parts) == 4 and parts[:2] == ["api", "media"] and parts[3] == "summary" and method == "GET":
        mt = parts[2].lower()
        if mt not in ("movie", "tv", "anime"):
            return 400, {"error": "不支持的媒体频道"}
        st = store.get_settings()
        summary = store.get_media_kpi_summary(mt, stalled_days=int(st.get("stalled_days") or 14))
        if mt == "anime":
            summary["seasonal_total"] = discover.get_seasonal_total()
        summary["inventory_enabled"] = bool(st.get("inventory_monitor_enabled", True))
        lib_id = str(st.get(f"emby_lib_{mt}") or "").strip()
        summary["inventory_bound"] = bool(lib_id)
        inv_total: int | None = None
        ms = media_server or getattr(discover, "media_server", None)
        if summary["inventory_enabled"] and lib_id and ms is not None:
            if hasattr(ms, "get_channel_inventory_count"):
                inv_total = ms.get_channel_inventory_count(mt)
            else:
                entry = getattr(ms, "_inv_cache", {}).get(lib_id)
                if entry:
                    try:
                        ts, rows = entry
                        if (time.monotonic() - float(ts)) < 60:
                            inv_total = len(rows)
                    except Exception:
                        inv_total = None
        summary["inventory_total"] = inv_total
        summary["channel_tag"] = resolve_channel_tags(st).get(mt, f"cmhub-ch-{mt}")
        return 200, {"summary": summary}

    if len(parts) == 4 and parts[:2] == ["api", "media"] and parts[3] == "inventory" and method == "GET":
        mt = parts[2].lower()
        if mt not in ("movie", "tv", "anime"):
            return 400, {"error": "不支持的媒体频道"}
        ms = media_server or getattr(discover, "media_server", None)
        st = store.get_settings()
        lib_id = str(st.get(f"emby_lib_{mt}") or "").strip()
        q = query.get("q") or ""
        sort = str(query.get("sort") or "date_desc").strip().lower() or "date_desc"
        page = max(1, _safe_int(query.get("page"), 1))
        page_size = max(1, min(100, _safe_int(query.get("page_size"), 30)))
        force = str(query.get("force") or "").strip().lower() in ("1", "true", "yes")
        try:
            if ms is None:
                raise MediaServerError("媒体库客户端未初始化")
            data = ms.fetch_channel_inventory(
                mt,
                q=q,
                sort=sort,
                page=page,
                page_size=page_size,
                force=force,
            )
            return 200, data
        except MediaServerError as e:
            return 200, {
                "enabled": bool(st.get("inventory_monitor_enabled", True)),
                "configured": ms.is_configured() if ms is not None else False,
                "error": str(e),
                "library_id": lib_id,
                "library_name": "",
                "items": [],
                "total": 0,
                "total_all": 0,
                "page": 1,
                "page_size": page_size,
                "total_pages": 1,
                "message": "",
            }

    if len(parts) == 4 and parts[:2] == ["api", "media"] and parts[3] == "downloads" and method == "GET":
        mt = parts[2].lower()
        if mt not in ("movie", "tv", "anime"):
            return 400, {"error": "不支持的媒体频道"}
        return 200, tasks.list_channel_downloads(mt)

    if len(parts) == 4 and parts[:2] == ["api", "media"] and parts[3] == "discover" and method == "GET":
        mt = parts[2].lower()
        if mt not in ("movie", "tv", "anime"):
            return 400, {"error": "不支持的媒体频道"}
        data = discover.discover(mt, query)
        return 200, data

    if len(parts) == 5 and parts[:2] == ["api", "media"] and parts[3] == "detail" and method == "GET":
        mt = parts[2].lower()
        item_id = parts[4]
        if mt not in ("movie", "tv", "anime"):
            return 400, {"error": "不支持的媒体频道"}
        if not _ITEM_ID_RE.match(item_id):
            return 400, {"error": "无效的条目编号"}
        src = query.get("source") or ""
        ak = query.get("anime_kind") or ""
        detail = discover.get_detail(mt, item_id, source=src, anime_kind=ak)
        return 200, {"item": detail}

    if path == "/api/media/anime/calendar" and method == "GET":
        wd_raw = (query.get("weekday") or "").strip()
        wd = int(wd_raw) if wd_raw.isdigit() and 1 <= int(wd_raw) <= 7 else None
        groups = discover.get_anime_calendar(weekday=wd)
        total = sum(len(g.get("items") or []) for g in groups)
        return 200, {"groups": groups, "total": total}

    # Tasks & Organize Logs
    if path == "/api/tasks" and method == "GET":
        mt = (query.get("media_type") or "").strip().lower()
        items = store.list_tasks(media_type=mt, limit=100)
        logs = store.list_organize_logs(media_type=mt, limit=50)
        return 200, {"tasks": items, "logs": logs}

    if path == "/api/tasks" and method == "POST":
        task = tasks.create_download_task(body)
        return 200, {"task": task}

    if path == "/api/tasks/sync" and method == "POST":
        res = tasks.sync_and_organize_active_tasks()
        return 200, res

    if path == "/api/downloads/delete-torrent" and method == "POST":
        h = str(body.get("hash") or "").strip()
        if not h:
            raise ValueError("缺少有效的种子哈希")
        res = tasks.delete_downloader_torrent(
            h,
            delete_files=bool(body.get("delete_files")),
            task_id=_safe_int(body.get("task_id"), 0),
        )
        return 200, res

    if path == "/api/downloads/boost-trackers" and method == "POST":
        h = str(body.get("hash") or "").strip()
        res = tasks.boost_torrent_trackers(h)
        return 200, res

    if len(parts) >= 3 and parts[:2] == ["api", "tasks"] and parts[2].isdigit():
        tid = int(parts[2])
        if len(parts) == 4 and parts[3] == "organize" and method == "POST":
            if not store.get_task(tid):
                return 404, {"error": "任务不存在"}
            override_src = str(body.get("source_path") or "").strip()
            # Optional metadata override before re-organizing
            patch_fields: dict[str, Any] = {}
            for k in ("title", "original_title", "year", "season", "episode", "episode_offset", "anime_kind", "organize_mode"):
                if k in body and body[k] is not None and body[k] != "":
                    patch_fields[k] = body[k]
            for k in ("season", "episode", "episode_offset"):
                if k in patch_fields:
                    val = patch_fields[k]
                    if isinstance(val, bool):
                        return 400, {"error": f"{k} 必须为整数"}
                    try:
                        num = int(val)
                    except (TypeError, ValueError):
                        return 400, {"error": f"{k} 必须为整数"}
                    if k != "episode_offset" and num < 0:
                        return 400, {"error": f"{k} 不能为负数"}
                    patch_fields[k] = num
            if "anime_kind" in patch_fields:
                ak = str(patch_fields["anime_kind"]).strip().lower()
                if ak not in ("tv", "movie", "ova"):
                    return 400, {"error": "anime_kind 仅支持 tv / movie / ova"}
                patch_fields["anime_kind"] = ak
            if "organize_mode" in patch_fields:
                om = str(patch_fields["organize_mode"]).strip().lower()
                if om not in ("move", "copy", "hardlink"):
                    return 400, {"error": "organize_mode 仅支持 move / copy / hardlink"}
                patch_fields["organize_mode"] = om
            if "title" in patch_fields:
                patch_fields["title"] = str(patch_fields["title"]).strip()
                if not patch_fields["title"]:
                    return 400, {"error": "标题不能为空"}
            if patch_fields:
                store.update_task(tid, **patch_fields)
            res = tasks.run_organize_for_task(tid, override_source=override_src)
            return 200, res
        if len(parts) == 4 and parts[3] == "repush" and method == "POST":
            try:
                task = tasks.repush_task(tid)
            except LookupError as e:
                return 404, {"error": str(e)}
            except ValueError as e:
                return 400, {"error": str(e)}
            except Exception as e:
                return 502, {"error": str(e)}
            return 200, {"ok": True, "task": task}
        if len(parts) == 3 and method == "DELETE":
            existing = store.get_task(tid)
            if not existing:
                return 404, {"error": "任务不存在"}
            if str(query.get("delete_torrent") or "").strip().lower() in ("1", "true", "yes"):
                th = str(existing.get("torrent_hash") or "").strip()
                if th:
                    delete_files = str(query.get("delete_files") or "").strip().lower() in ("1", "true", "yes")
                    try:
                        tasks.delete_downloader_torrent(th, delete_files=delete_files, task_id=0)
                    except Exception:
                        pass
            ok = store.delete_task(tid)
            if not ok:
                return 404, {"error": "任务不存在"}
            return 200, {"ok": True}

    return 404, {"error": "接口不存在"}
