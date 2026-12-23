# -*- coding: utf-8 -*-
"""Indexer registry: instantiates adapters, routes by media category, runs concurrent search & health tests."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from app.db import DataStore
from app.indexers.base import BaseIndexer, IndexerError, TorrentResult
from app.indexers.matcher import filter_and_sort_results, group_results_by_subgroup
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

    def test_all_enabled(self) -> dict[str, Any]:
        """Concurrently test all enabled indexers and persist latest latency/status."""
        all_indexers = self.store.list_indexers(include_secrets=True)
        targets = [idx for idx in all_indexers if idx.get("enabled")]
        if not targets:
            return {"ok": True, "total": 0, "passed": 0, "failed": 0, "results": []}

        results: list[dict[str, Any]] = []

        def _test_one(cfg: dict[str, Any]) -> dict[str, Any]:
            r = self.test_indexer_config(cfg, persist_id=int(cfg["id"]))
            return {
                "id": int(cfg["id"]),
                "name": str(cfg.get("name") or ""),
                "ok": bool(r.get("ok")),
                "latency_ms": int(r.get("latency_ms") or 0),
                "message": str(r.get("message") or ""),
            }

        with ThreadPoolExecutor(max_workers=min(6, len(targets))) as pool:
            futs = [pool.submit(_test_one, cfg) for cfg in targets]
            for fut in as_completed(futs):
                try:
                    results.append(fut.result())
                except Exception as e:
                    results.append({"id": 0, "name": "", "ok": False, "latency_ms": 0, "message": str(e)})

        passed = sum(1 for r in results if r["ok"])
        failed = len(results) - passed
        return {
            "ok": failed == 0,
            "total": len(results),
            "passed": passed,
            "failed": failed,
            "results": sorted(results, key=lambda x: x["id"]),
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

    def smart_search_media(
        self,
        *,
        media_type: str,
        title: str,
        original_title: str = "",
        year: str = "",
        season: int = 1,
        anime_kind: str = "",
    ) -> dict[str, Any]:
        """Accurate bilingual smart search across channel indexers, grouped by subgroup."""
        import re

        mt = (media_type or "movie").lower()
        t_cn = (title or "").strip()
        t_orig = (original_title or "").strip()
        yr = re.sub(r"[^0-9]", "", str(year or ""))[:4]
        s_num = max(1, int(season or 1))

        # Clean season suffix from base title for broader accurate matching
        base_cn = re.sub(r"\s*(第[一二三四五六七八九十0-9]+[季期部]|Season\s*\d+|S\d{1,2})\s*$", "", t_cn, flags=re.I).strip() or t_cn
        base_orig = re.sub(r"\s*(第[一二三四五六七八九十0-9]+[季期部]|Season\s*\d+|S\d{1,2})\s*$", "", t_orig, flags=re.I).strip() or t_orig

        def _is_ascii(s: str) -> bool:
            return bool(s) and all(ord(c) < 128 for c in s)

        queries: list[str] = []
        if mt == "movie" or (mt == "anime" and anime_kind == "movie"):
            if base_orig and _is_ascii(base_orig):
                queries.append(f"{base_orig} {yr}".strip())
            if base_cn and base_cn not in queries:
                queries.append(base_cn)
            if base_orig and base_orig not in queries and not _is_ascii(base_orig):
                queries.append(base_orig)
        elif mt == "tv":
            if base_orig and _is_ascii(base_orig):
                queries.append(f"{base_orig} S{s_num:02d}")
            if base_cn and base_cn not in queries:
                queries.append(base_cn)
            if base_orig and base_orig not in queries:
                queries.append(base_orig)
        else:
            # Anime: query Chinese title (Mikan/DMHY/Bangumi.moe/ACGNX/Kisssub/Comicat) + original title (Nyaa/nekoBT)
            if t_cn:
                queries.append(t_cn)
            if base_cn and base_cn != t_cn:
                queries.append(base_cn)
            if base_orig and base_orig not in queries:
                queries.append(base_orig)

        queries = [q for q in queries if q][:2]
        if not queries:
            return {"results": [], "groups": [], "stats": [], "queries": [], "message": "缺少有效作品标题"}

        settings = self.store.get_settings()
        proxy_url = str(settings.get("proxy_url") or "").strip() if settings.get("proxy_enabled") else ""
        targets = [
            idx for idx in self.store.list_indexers(include_secrets=True)
            if idx["enabled"] and mt in (idx.get("categories") or [])
        ]
        if not targets:
            return {
                "results": [],
                "groups": [],
                "stats": [],
                "queries": queries,
                "message": "当前媒体分类暂无已启用的索引器，请先在索引管理中添加并勾选对应分类。",
            }

        raw_results: list[TorrentResult] = []
        stats_map: dict[int, dict[str, Any]] = {}

        def _run_pair(cfg: dict[str, Any], q: str) -> tuple[dict[str, Any], list[TorrentResult]]:
            t0 = time.monotonic()
            try:
                adapter = build_adapter(cfg, proxy_url=proxy_url)
                items = adapter.search(q, media_type=mt, limit=80)
                ms = int((time.monotonic() - t0) * 1000)
                self.store.update_indexer_health(cfg["id"], "ok", ms, "")
                return (
                    {"indexer_id": cfg["id"], "indexer_name": cfg["name"], "ok": True, "count": len(items), "latency_ms": ms, "error": ""},
                    items,
                )
            except Exception as e:
                ms = int((time.monotonic() - t0) * 1000)
                return (
                    {"indexer_id": cfg["id"], "indexer_name": cfg["name"], "ok": False, "count": 0, "latency_ms": ms, "error": str(e)},
                    [],
                )

        # Smart routing: CJK queries primarily hit CJK anime sites, ASCII queries hit international sites (or all if single query)
        jobs: list[tuple[dict[str, Any], str]] = []
        cjk_hosts = ("mikan", "dmhy", "bangumi.moe", "acgnx", "kisssub", "comicat")
        for cfg in targets:
            url_blob = f"{cfg.get('base_url', '')} {cfg.get('rss_url', '')}".lower()
            is_cjk_site = any(h in url_blob for h in cjk_hosts)
            if len(queries) == 1:
                jobs.append((cfg, queries[0]))
            else:
                q_cjk = next((q for q in queries if not _is_ascii(q)), queries[0])
                q_ascii = next((q for q in queries if _is_ascii(q)), queries[-1])
                if mt == "anime":
                    jobs.append((cfg, q_cjk if is_cjk_site else q_ascii))
                else:
                    jobs.append((cfg, q_ascii if not is_cjk_site else q_cjk))

        with ThreadPoolExecutor(max_workers=min(10, len(jobs))) as pool:
            futs = [pool.submit(_run_pair, cfg, q) for cfg, q in jobs]
            for fut in as_completed(futs):
                st, items = fut.result()
                stats_map[st["indexer_id"]] = st
                raw_results.extend(items)

        # Ani-RSS style Mikan Bangumi subgroup discovery for complete anime episode lists & exact RSS links
        mikan_subgroup_rss: dict[str, str] = {}
        if mt == "anime" and any("mikan" in f"{c.get('base_url','')} {c.get('rss_url','')}".lower() for c in targets):
            try:
                mikan_items, mikan_subgroup_rss = self._fetch_mikan_bangumi_complete(
                    base_cn or t_cn, proxy_url=proxy_url
                )
                raw_results.extend(mikan_items)
            except Exception:
                pass

        # Filter obvious false positives by requiring token match against title or original_title
        def _tokens(s: str) -> list[str]:
            toks = re.findall(r"[\u4e00-\u9fff\u3040-\u30ff]{2,}|[A-Za-z0-9]{3,}", s.lower())
            stop = {"the", "and", "for", "season", "part", "movie", "ova", "1080p", "2160p", "720p"}
            return [t for t in toks if t not in stop]

        ref_tokens = list(dict.fromkeys(_tokens(base_cn) + _tokens(base_orig)))
        filtered_raw: list[TorrentResult] = []
        for r in raw_results:
            rt = (r.title or "").lower()
            if ref_tokens and r.indexer_name != "Mikan 番剧页":
                if not any(tok in rt for tok in ref_tokens):
                    continue
            filtered_raw.append(r)

        excludes = settings.get("global_exclude_keywords") or []
        is_single_film = mt == "movie" or (mt == "anime" and anime_kind == "movie")
        ranked = filter_and_sort_results(
            filtered_raw if filtered_raw else raw_results,
            exclude_keywords=excludes if isinstance(excludes, list) else [],
            prefer_pack=False,
            default_season=s_num,
            media_type=mt,
            sort_by_activity=is_single_film,
        )

        # Keep season-matched items when explicit season is parsed (preserve absolute-numbered anime episodes too)
        if mt == "tv":
            season_filtered = [r for r in ranked if r.season is None or r.season == s_num]
            if season_filtered:
                ranked = season_filtered

        res_dicts = [r.to_dict() for r in ranked]
        groups = group_results_by_subgroup(res_dicts)
        if mikan_subgroup_rss:
            for g in groups:
                sg_l = str(g.get("subgroup") or "").strip().lower()
                if sg_l and sg_l in mikan_subgroup_rss:
                    g["rss_url"] = mikan_subgroup_rss[sg_l]
        return {
            "results": res_dicts,
            "groups": groups,
            "stats": list(stats_map.values()),
            "queries": queries,
            "message": "",
        }

    @staticmethod
    def _fetch_mikan_bangumi_complete(query: str, *, proxy_url: str = "") -> tuple[list[TorrentResult], dict[str, str]]:
        """Ani-RSS inspired Mikan Bangumi lookup: finds exact bangumiId, subgroup RSS links & full episode table."""
        import urllib.parse
        from lxml import html as lxml_html
        from app.core.http_client import http_request
        from app.indexers.base import parse_size_bytes

        q = (query or "").strip()
        if not q:
            return [], {}
        mikan_base = "https://mikanani.me"
        search_url = f"{mikan_base}/Home/Search?searchstr={urllib.parse.quote(q)}"
        resp = http_request(search_url, proxy_url=proxy_url, timeout=10)
        doc = lxml_html.fromstring(resp.text())
        # First matching Bangumi link on Mikan search page
        bangumi_links = doc.xpath("//a[contains(@href, '/Home/Bangumi/')]/@href")
        if not bangumi_links:
            return [], {}
        bgm_href = bangumi_links[0]
        bgm_id_m = re.search(r"/Home/Bangumi/(\d+)", bgm_href)
        if not bgm_id_m:
            return [], {}
        mikan_bid = bgm_id_m.group(1)

        page_resp = http_request(f"{mikan_base}/Home/Bangumi/{mikan_bid}", proxy_url=proxy_url, timeout=10)
        pdoc = lxml_html.fromstring(page_resp.text())

        subgroup_rss: dict[str, str] = {}
        items: list[TorrentResult] = []
        # Each subgroup section has <div class="subgroup-text" id="sgid"> followed by <table class="table table-striped tbl-border fadeIn">
        sg_headers = pdoc.xpath("//div[contains(@class, 'subgroup-text')]")
        for hdr in sg_headers:
            sg_id = str(hdr.attrib.get("id") or "").strip()
            a_texts = [t.strip() for t in hdr.xpath("./a[1]//text()") if t.strip()]
            sg_name = a_texts[0] if a_texts else ""
            if not sg_name:
                raw_txts = [t.strip() for t in hdr.xpath(".//text()") if t.strip() and t.strip() not in ("订阅", "RSS")]
                sg_name = raw_txts[0] if raw_txts else ""
            rss_hrefs = hdr.xpath(".//a[contains(@href, '/RSS/Bangumi')]/@href")
            if sg_name and rss_hrefs:
                subgroup_rss[sg_name.lower()] = urllib.parse.urljoin(mikan_base, rss_hrefs[0])

            # Following sibling table rows
            tables = hdr.xpath("following-sibling::table[1]")
            if not tables:
                continue
            for tr in tables[0].xpath(".//tbody/tr"):
                tds = tr.xpath("./td")
                if len(tds) < 3:
                    continue
                magnet_a = tr.xpath(".//a[contains(@class, 'js-magnet')]/@data-clipboard-text")
                torrent_a = tr.xpath(".//a[contains(@href, '/Download/')]/@href")
                title_a = tr.xpath(".//a[contains(@class, 'magnet-link-wrap')]/text()")
                title = (title_a[0] if title_a else "".join(tds[0].itertext())).strip()
                if not title:
                    continue
                size_txt = "".join(tds[1].itertext()).strip() if len(tds) > 1 else ""
                dl_url = urllib.parse.urljoin(mikan_base, torrent_a[0]) if torrent_a else ""
                mag_url = magnet_a[0].strip() if magnet_a else ""
                items.append(
                    TorrentResult(
                        title=title,
                        download_url=dl_url,
                        magnet_url=mag_url,
                        size_bytes=parse_size_bytes(size_txt),
                        indexer_id=0,
                        indexer_name="Mikan 番剧页",
                        category="anime",
                        subgroup=sg_name,
                    )
                )
        return items, subgroup_rss
