# -*- coding: utf-8 -*-
"""Media channel discovery, detail, calendar, KPI summary, and bound download/organize task APIs."""
from __future__ import annotations

from typing import Any

from app.db import DataStore
from app.services.discover_service import DiscoverService
from app.services.task_service import TaskService


def handle_media(
    method: str,
    path: str,
    query: dict[str, str],
    body: dict[str, Any],
    store: DataStore,
    discover: DiscoverService,
    tasks: TaskService,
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
        return 200, {"summary": summary}

    if len(parts) == 4 and parts[:2] == ["api", "media"] and parts[3] == "discover" and method == "GET":
        mt = parts[2].lower()
        if mt not in ("movie", "tv", "anime"):
            return 400, {"error": "不支持的媒体频道"}
        data = discover.discover(mt, query)
        return 200, data

    if len(parts) == 5 and parts[:2] == ["api", "media"] and parts[3] == "detail" and method == "GET":
        mt = parts[2].lower()
        item_id = parts[4]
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

    if len(parts) >= 3 and parts[:2] == ["api", "tasks"] and parts[2].isdigit():
        tid = int(parts[2])
        if len(parts) == 4 and parts[3] == "organize" and method == "POST":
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
        if len(parts) == 3 and method == "DELETE":
            ok = store.delete_task(tid)
            if not ok:
                return 404, {"error": "任务不存在"}
            return 200, {"ok": True}

    return 404, {"error": "接口不存在"}
