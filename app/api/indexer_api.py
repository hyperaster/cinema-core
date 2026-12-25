# -*- coding: utf-8 -*-
"""Indexer management, YAML spec reference, health testing, and routed search endpoints."""
from __future__ import annotations

from typing import Any

from app.db import DataStore
from app.indexers.registry import IndexerRegistry
from app.indexers.yaml_engine import YAML_SPEC_GUIDE


def handle_indexers(
    method: str,
    path: str,
    body: dict[str, Any],
    store: DataStore,
    registry: IndexerRegistry,
) -> tuple[int, dict[str, Any]]:
    if method == "GET" and path == "/api/indexers":
        items = store.list_indexers(include_secrets=False)
        return 200, {"items": items}

    if method == "GET" and path == "/api/indexers/yaml-spec":
        return 200, {"spec": YAML_SPEC_GUIDE}

    if method == "POST" and path == "/api/indexers":
        registry.validate_config(body)
        created = store.create_indexer(body)
        return 200, {"item": created}

    if method == "POST" and path == "/api/indexers/test-draft":
        registry.validate_config(body)
        res = registry.test_indexer_config(body, persist_id=0)
        return 200, res

    if method == "POST" and path == "/api/indexers/test-all":
        res = registry.test_all_enabled()
        return 200, res

    if method == "POST" and path == "/api/indexers/smart-search":
        res = registry.smart_search_media(
            media_type=str(body.get("media_type") or "movie"),
            title=str(body.get("title") or ""),
            original_title=str(body.get("original_title") or ""),
            year=str(body.get("year") or ""),
            season=int(body.get("season") or 1),
            anime_kind=str(body.get("anime_kind") or ""),
            season_episode_count=int(body.get("season_episode_count") or 0),
            season_episode_offset=int(body.get("season_episode_offset") or 0),
        )
        return 200, res

    if method == "POST" and path == "/api/indexers/search":
        q = str(body.get("query") or "").strip()
        media_type = str(body.get("media_type") or "").strip().lower()
        indexer_ids = body.get("indexer_ids")
        if isinstance(indexer_ids, list):
            indexer_ids = [int(x) for x in indexer_ids if str(x).isdigit()]
        else:
            indexer_ids = None
        prefer_pack = bool(body.get("prefer_pack", False))
        res = registry.search(
            q,
            media_type=media_type,
            indexer_ids=indexer_ids,
            prefer_pack=prefer_pack,
        )
        return 200, res

    # /api/indexers/<id> or /api/indexers/<id>/test
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 3 and parts[0] == "api" and parts[1] == "indexers" and parts[2].isdigit():
        idx_id = int(parts[2])
        if len(parts) == 3 and method == "PUT":
            existing = store.get_indexer(idx_id, include_secrets=True)
            if not existing:
                return 404, {"error": "索引器不存在"}
            merged = dict(existing)
            merged.update(body)
            registry.validate_config(merged)
            updated = store.update_indexer(idx_id, body)
            return 200, {"item": updated}
        if len(parts) == 3 and method == "DELETE":
            ok = store.delete_indexer(idx_id)
            if not ok:
                return 404, {"error": "索引器不存在"}
            return 200, {"ok": True}
        if len(parts) == 4 and parts[3] == "test" and method == "POST":
            cfg = store.get_indexer(idx_id, include_secrets=True)
            if not cfg:
                return 404, {"error": "索引器不存在"}
            res = registry.test_indexer_config(cfg, persist_id=idx_id)
            return 200, res

    return 404, {"error": "接口不存在"}
