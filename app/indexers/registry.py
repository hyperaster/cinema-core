# -*- coding: utf-8 -*-
"""Indexer registry: instantiates adapters, routes by media category, runs concurrent search & health tests."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from app.db import DataStore
from app.indexers.base import BaseIndexer, IndexerError, TorrentResult
from app.indexers.matcher import filter_and_sort_results
from app.indexers.rss_adapter import RssIndexer
from app.indexers.torznab_adapter import TorznabIndexer
from app.indexers.yaml_engine import YamlIndexer, validate_yaml_definition


def build_adapter(cfg: dict[str, Any], proxy_url: str = "") -> BaseIndexer:
    atype = str(cfg.get("adapter_type") or "").lower()
    if atype == "rss":
        return RssIndexer(cfg, proxy_url=proxy_url)
    if atype == "torznab":
        return TorznabIndexer(cfg, proxy_url=proxy_url)
    if atype == "yaml":
        return YamlIndexer(cfg, proxy_url=proxy_url)
    raise IndexerError(f"不支持的索引器类型: {atype}")


class IndexerRegistry:
    def __init__(self, store: DataStore):
        self.store = store

    def _get_proxy_url(self) -> str:
        st = self.store.get_settings()
        return str(st.get("proxy_url") or "").strip() if st.get("proxy_enabled") else ""

    def validate_config(self, payload: dict[str, Any]) -> None:
        atype = str(payload.get("adapter_type") or "").lower()
        if atype == "rss":
            if not str(payload.get("rss_url") or payload.get("base_url") or "").strip():
                raise ValueError("RSS 索引器必须填写订阅地址")
        elif atype == "torznab":
            if not str(payload.get("base_url") or "").strip():
                raise ValueError("TORZNAB 索引器必须填写接口地址")
        elif atype == "yaml":
            validate_yaml_definition(str(payload.get("yaml_content") or ""))
        else:
            raise ValueError("索引器类型仅支持 yaml / rss / torznab")

    def test_indexer_config(self, cfg: dict[str, Any], persist_id: int = 0) -> dict[str, Any]:
        proxy_url = self._get_proxy_url()
        t0 = time.monotonic()
        try:
            adapter = build_adapter(cfg, proxy_url=proxy_url)
            res = adapter.test()
            ms = int((time.monotonic() - t0) * 1000)
            if persist_id:
                self.store.update_indexer_health(persist_id, "ok", ms, "")
            return {
                "ok": True,
                "latency_ms": ms,
                "sample_count": int(res.get("sample_count", 0)),
                "message": str(res.get("message") or "连通正常"),
            }
        except Exception as e:
            ms = int((time.monotonic() - t0) * 1000)
            msg = str(e)
            if persist_id:
                self.store.update_indexer_health(persist_id, "error", ms, msg)
            return {
                "ok": False,
                "latency_ms": ms,
                "sample_count": 0,
                "message": msg,
            }

    def search(
        self,
        query: str,
        *,
        media_type: str = "",
        indexer_ids: list[int] | None = None,
        prefer_pack: bool = False,
        limit_per_indexer: int = 40,
    ) -> dict[str, Any]:
        settings = self.store.get_settings()
        proxy_url = str(settings.get("proxy_url") or "").strip() if settings.get("proxy_enabled") else ""
        all_indexers = self.store.list_indexers(include_secrets=True)

        targets: list[dict[str, Any]] = []
        id_set = set(indexer_ids) if indexer_ids else None
        for idx in all_indexers:
            if not idx["enabled"]:
                continue
            if id_set is not None and idx["id"] not in id_set:
                continue
            if media_type and media_type not in (idx.get("categories") or []):
                continue
            targets.append(idx)

        if not targets:
            return {
                "results": [],
                "stats": [],
                "message": "当前媒体分类暂无已启用的索引器，请先在索引管理中添加并勾选对应分类。",
            }

        raw_results: list[TorrentResult] = []
        stats: list[dict[str, Any]] = []

        def _run_one(cfg: dict[str, Any]) -> tuple[dict[str, Any], list[TorrentResult]]:
            t0 = time.monotonic()
            try:
                adapter = build_adapter(cfg, proxy_url=proxy_url)
                items = adapter.search(query, media_type=media_type, limit=limit_per_indexer)
                ms = int((time.monotonic() - t0) * 1000)
                self.store.update_indexer_health(cfg["id"], "ok", ms, "")
                return (
                    {
                        "indexer_id": cfg["id"],
                        "indexer_name": cfg["name"],
                        "ok": True,
                        "count": len(items),
                        "latency_ms": ms,
                        "error": "",
                    },
                    items,
                )
            except Exception as e:
                ms = int((time.monotonic() - t0) * 1000)
                self.store.update_indexer_health(cfg["id"], "error", ms, str(e))
                return (
                    {
                        "indexer_id": cfg["id"],
                        "indexer_name": cfg["name"],
                        "ok": False,
                        "count": 0,
                        "latency_ms": ms,
                        "error": str(e),
                    },
                    [],
                )

        max_workers = min(8, len(targets))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = [pool.submit(_run_one, cfg) for cfg in targets]
            for fut in as_completed(futs):
                st, items = fut.result()
                stats.append(st)
                raw_results.extend(items)

        excludes = settings.get("global_exclude_keywords") or []
        ranked = filter_and_sort_results(
            raw_results,
            exclude_keywords=excludes if isinstance(excludes, list) else [],
            prefer_pack=prefer_pack,
        )
        return {
            "results": [r.to_dict() for r in ranked],
            "stats": stats,
            "message": "",
        }
