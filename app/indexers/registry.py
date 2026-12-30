# -*- coding: utf-8 -*-
"""Indexer registry: instantiates adapters, routes by media category, runs concurrent search & health tests."""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from app.core.tracker_scrape import scrape_live_peers
from app.core.trackers import enrich_magnet_with_trackers
from app.db import DataStore
from app.indexers.base import BaseIndexer, IndexerError, TorrentResult
from app.indexers.matcher import filter_and_sort_results, group_results_by_subgroup
from app.indexers.rss_adapter import RssIndexer
from app.indexers.torznab_adapter import TorznabIndexer
from app.indexers.yaml_engine import YamlIndexer, validate_yaml_definition
from app.metadata.tmdb import TmdbClient

_CJK_HOST_MARKERS = ("mikan", "dmhy", "bangumi.moe", "acgnx", "kisssub", "comicat")
_INTL_LIVE_MARKERS = (
    "knaben",
    "apibay",
    "the pirate bay",
    "yts",
    "accel.li",
    "eztv",
    "limetorrents",
    "torrentdownloads",
)
_DHT_CRAWLER_MARKERS = ("solidtorrents", "bitsearch", "torrents-csv", "btdig")
_STALE_DHT_MARKERS = ("solidtorrents", "bitsearch", "torrents-csv", "btdig")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")


def _strip_trailing_year(query: str) -> str:
    return re.sub(r"\s+(?:19|20)\d{2}$", "", (query or "").strip()).strip()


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
            rss_target = str(payload.get("rss_url") or payload.get("base_url") or "").strip()
            if not rss_target:
                raise ValueError("RSS 索引器必须填写订阅地址")
            if not rss_target.startswith(("http://", "https://")):
                raise ValueError("RSS 订阅地址必须以 http:// 或 https:// 开头")
        elif atype == "torznab":
            base_target = str(payload.get("base_url") or "").strip()
            if not base_target:
                raise ValueError("TORZNAB 索引器必须填写接口地址")
            if not base_target.startswith(("http://", "https://")):
                raise ValueError("TORZNAB 接口地址必须以 http:// 或 https:// 开头")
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

    def smart_search_media(
        self,
        *,
        media_type: str,
        title: str,
        original_title: str = "",
        year: str = "",
        season: int = 1,
        anime_kind: str = "",
        season_episode_count: int = 0,
        season_episode_offset: int = 0,
        english_title: str = "",
        tmdb_id: str = "",
    ) -> dict[str, Any]:
        """Accurate bilingual smart search across channel indexers, strictly aligned by title, year/sequel, and season."""
        import math
        import re
        from app.organizer.parser import (
            extract_dual_ep_offset,
            extract_explicit_season,
            extract_pack_ep_range,
            extract_season_range,
        )

        mt = (media_type or "movie").lower()
        t_cn = (title or "").strip()
        t_orig = (original_title or "").strip()
        t_en = (english_title or "").strip()
        yr = re.sub(r"[^0-9]", "", str(year or ""))[:4]
        s_num = max(1, int(season or 1))
        ep_cnt = max(0, int(season_episode_count or 0))
        ep_off = max(0, int(season_episode_offset or 0))
        is_single_film = mt == "movie" or (mt == "anime" and anime_kind == "movie")

        # Resolve English release title from TMDB when caller only supplied a Chinese title.
        if not t_en and tmdb_id and mt in ("movie", "tv"):
            try:
                t_en = TmdbClient(self.store).resolve_english_title(mt, str(tmdb_id).strip()).strip()
            except Exception:
                t_en = ""

        _CN_NUMS = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九", 10: "十"}

        # Clean season suffix from base title for series; preserve sequel numbers for movies!
        if is_single_film:
            base_cn = t_cn
            base_orig = t_orig
        else:
            base_cn = re.sub(r"\s*(第[一二三四五六七八九十0-9]+[季期部]|Season\s*\d+|S\d{1,2})\s*$", "", t_cn, flags=re.I).strip() or t_cn
            base_orig = re.sub(r"\s*(第[一二三四五六七八九十0-9]+[季期部]|Season\s*\d+|S\d{1,2})\s*$", "", t_orig, flags=re.I).strip() or t_orig

        def _is_ascii(s: str) -> bool:
            return bool(s) and all(ord(c) < 128 for c in s)

        def _clean_q(s: str) -> str:
            return re.sub(r"\s+", " ", re.sub(r"[:：/·'\"!?！？]+", " ", s or "")).strip()

        def _strip_tech_for_sequel(s: str) -> str:
            t = re.sub(r"(?<![A-Za-z0-9])(?:2160p|1080p|1080i|720p|480p|4k|uhd|fhd|hdr10\+?|hdr|dv|h\.?26[45]|x26[45]|av1|hevc|avc|10bit|8bit|3d|aac\d*(?:\.\d)?|ddp?\d(?:\.\d)?|ac3|dts|atmos|5\.1|7\.1|2\.0|6ch|2ch|web-?dl|webrip|bluray|bdrip|remux)(?![A-Za-z0-9])", " ", s or "", flags=re.I)
            t = re.sub(r"(?<![0-9])(?:19\d{2}|20[0-3]\d)(?![0-9])", " ", t)
            return t

        _WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                     "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10,
                     "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

        def _extract_sequel_num(s: str) -> int | None:
            cleaned = _strip_tech_for_sequel(s)
            m = re.search(r"(?<![A-Za-z0-9])(?:part|chapter|vol\.?)\s*(?P<n>[2-9]|10|two|three|four|five|six|seven|eight|nine|ten|ii|iii|iv|v|vi|vii|viii|ix|x)(?![A-Za-z0-9])", cleaned, re.I)
            if m:
                raw_n = m.group("n").lower()
                return int(raw_n) if raw_n.isdigit() else _WORD_NUM.get(raw_n)
            m = re.search(r"第\s*(?P<n>[2-9]|[二三四五六七八九])\s*[部集]", cleaned)
            if m:
                raw_n = m.group("n")
                return int(raw_n) if raw_n.isdigit() else _WORD_NUM.get(raw_n)
            # Trailing digit right after CJK title (e.g. '沙丘2', '复仇者联盟5', '阿凡达3')
            m = re.search(r"[\u4e00-\u9fff]\s*(?P<n>[2-9])(?![0-9pP])", cleaned)
            if m:
                return int(m.group("n"))
            # Standalone Roman numeral II..VIII or trailing single digit 2..9 in English title
            m = re.search(r"(?<![A-Za-z0-9])(?P<n>ii|iii|iv|vi|vii|viii)(?![A-Za-z0-9])", cleaned, re.I)
            if m:
                return _WORD_NUM.get(m.group("n").lower())
            m = re.search(r"[A-Za-z]{2,}[\s._:-]+(?P<n>[2-9])(?=$|[\s._:\-\[\(])", cleaned)
            if m:
                return int(m.group("n"))
            return None

        def _extract_years(s: str) -> list[int]:
            return [int(y) for y in re.findall(r"(?<![0-9])(19[2-9]\d|20[0-3]\d)(?![0-9])", s or "")]

        # Keep genre-like title words such as "movie"/"ova": treating them as stop words
        # made titles like "Test Movie" reduce to ["test"] and leak unrelated releases.
        _STOP = {"the", "and", "for", "of", "in", "on", "to", "at", "by", "an", "season", "1080p", "2160p", "720p"}

        def _variant_tokens(s: str) -> list[str]:
            low = (s or "").lower()
            raw_toks = re.findall(r"[\u4e00-\u9fff\u3040-\u30ff]{2,}|[a-z0-9]{2,}", low)
            toks = [t for t in raw_toks if t not in _STOP]
            return toks if toks else raw_toks

        def _matches_title_strict(torrent_title: str, variants: list[str]) -> bool:
            rt = (torrent_title or "").lower()
            rt_compact = re.sub(r"[\s._:\-·'\"!?！？\[\]()（）【】]+", "", rt)
            valid_vars = [v for v in variants if v and v.strip()]
            if not valid_vars:
                return True
            for v in valid_vars:
                toks = _variant_tokens(v)
                if not toks:
                    continue
                hits = sum(1 for tok in toks if (tok in rt or tok in rt_compact))
                needed = len(toks) if len(toks) <= 4 else math.ceil(len(toks) * 0.75)
                if hits >= needed:
                    return True
            return False

        # Build channel- & season-accurate search queries
        en_candidate = t_en if _is_ascii(t_en) else (base_orig if _is_ascii(base_orig) else "")
        queries: list[str] = []
        if is_single_film:
            if en_candidate:
                q_en_yr = f"{_clean_q(en_candidate)} {yr}".strip()
                if q_en_yr and q_en_yr not in queries:
                    queries.append(q_en_yr)
            if base_cn and base_cn not in queries:
                queries.append(base_cn)
            if base_orig and base_orig not in queries:
                queries.append(base_orig)
        elif mt == "tv":
            if en_candidate:
                q_en_s = f"{_clean_q(en_candidate)} S{s_num:02d}"
                if q_en_s not in queries:
                    queries.append(q_en_s)
            if base_cn:
                q_cn = f"{base_cn} 第{_CN_NUMS.get(s_num, str(s_num))}季" if s_num > 1 else base_cn
                if q_cn not in queries:
                    queries.append(q_cn)
                if s_num > 1 and base_cn not in queries and not en_candidate:
                    queries.append(f"{base_cn} S{s_num:02d}")
            if base_orig and not _is_ascii(base_orig) and base_orig not in queries:
                queries.append(base_orig)
        else:
            # Anime TV / OVA: season-targeted CJK query + original title query
            if base_cn:
                if s_num > 1:
                    queries.append(f"{base_cn} 第{_CN_NUMS.get(s_num, str(s_num))}季")
                if base_cn not in queries:
                    queries.append(base_cn)
            if base_orig and base_orig not in queries:
                if s_num > 1 and _is_ascii(base_orig):
                    queries.append(f"{_clean_q(base_orig)} S{s_num:02d}")
                else:
                    queries.append(base_orig)

        queries = [q for q in queries if q][:3]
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

        # Smart routing: CJK queries hit CJK sites, ASCII/English queries hit international sites,
        # bilingual DHT crawlers query both; YTS query_term never gets a trailing release year.
        jobs: list[tuple[dict[str, Any], str]] = []
        q_cjk = next((q for q in queries if not _is_ascii(q)), "")
        q_ascii = next((q for q in queries if _is_ascii(q)), "")
        en_query = _clean_q(en_candidate) if en_candidate else ""
        anime_series = mt == "anime" and not is_single_film
        for cfg in targets:
            url_blob = f"{cfg.get('base_url', '')} {cfg.get('rss_url', '')}".lower()
            blob = f"{cfg.get('name', '')} {url_blob}".lower()
            is_cjk_site = any(h in url_blob for h in _CJK_HOST_MARKERS)
            if anime_series:
                if len(queries) == 1:
                    jobs.append((cfg, queries[0]))
                else:
                    jobs.append((cfg, (q_cjk if is_cjk_site else q_ascii) or queries[0]))
                continue
            # Movie / TV / Anime movie routing
            if is_cjk_site:
                jobs.append((cfg, q_cjk or queries[0]))
                continue
            if any(k in blob for k in _INTL_LIVE_MARKERS):
                if ("yts" in blob) or ("accel.li" in blob):
                    if en_query:
                        q_send = _strip_trailing_year(en_query) or en_query
                    elif q_ascii:
                        q_send = _strip_trailing_year(q_ascii) or q_ascii
                    else:
                        q_send = queries[0]
                else:
                    q_send = q_ascii or en_query or queries[0]
                jobs.append((cfg, q_send))
                continue
            if any(k in blob for k in _DHT_CRAWLER_MARKERS):
                if q_cjk and q_ascii and q_cjk != q_ascii:
                    jobs.append((cfg, q_cjk))
                    jobs.append((cfg, q_ascii))
                else:
                    jobs.append((cfg, q_cjk or q_ascii or queries[0]))
                continue
            if len(queries) == 1:
                jobs.append((cfg, queries[0]))
            else:
                jobs.append((cfg, q_ascii or en_query or queries[0]))

        with ThreadPoolExecutor(max_workers=min(10, len(jobs))) as pool:
            futs = [pool.submit(_run_pair, cfg, q) for cfg, q in jobs]
            for fut in as_completed(futs):
                st, items = fut.result()
                stats_map[st["indexer_id"]] = st
                raw_results.extend(items)

        # Season-accurate Mikan Bangumi lookup (strictly matches requested season, never grabs wrong season!)
        mikan_subgroup_rss: dict[str, str] = {}
        if mt == "anime" and not is_single_film and any("mikan" in f"{c.get('base_url','')} {c.get('rss_url','')}".lower() for c in targets):
            try:
                mikan_items, mikan_subgroup_rss = self._fetch_mikan_bangumi_complete(
                    base_cn or t_cn,
                    season=s_num,
                    anime_kind=anime_kind or "tv",
                    proxy_url=proxy_url,
                )
                raw_results.extend(mikan_items)
            except Exception:
                pass

        title_variants = [v for v in (base_cn, base_orig, t_cn, t_orig, t_en) if v]
        req_sequel = _extract_sequel_num(base_orig) or _extract_sequel_num(base_cn) if is_single_film else None
        req_year_int = int(yr) if yr.isdigit() else 0

        filtered_raw: list[TorrentResult] = []
        for r in raw_results:
            from_mikan_verified = (r.indexer_name == "Mikan 番剧页")
            if not from_mikan_verified:
                if not _matches_title_strict(r.title, title_variants):
                    continue
                if is_single_film:
                    # Guard against wrong sequel (e.g. Dune Part Two when user selected Dune: Part Three or Dune 2021)
                    tor_sequel = _extract_sequel_num(r.title)
                    if req_sequel is not None:
                        if tor_sequel != req_sequel:
                            continue
                    elif tor_sequel is not None:
                        continue
                    # Guard against wrong release year or multi-year anthology/soundtrack ranges (e.g. '2021-2026')
                    if req_year_int > 0:
                        tor_years = _extract_years(r.title)
                        if tor_years and not all(abs(ty - req_year_int) <= 1 for ty in tor_years):
                            continue
            filtered_raw.append(r)

        # Ensure every magnet carries public trackers before ranking/returning.
        for r in filtered_raw:
            if r.magnet_url and r.magnet_url.lower().startswith("magnet:"):
                r.magnet_url = enrich_magnet_with_trackers(r.magnet_url, display_name=r.title)

        excludes = settings.get("global_exclude_keywords") or []
        exclude_list = excludes if isinstance(excludes, list) else []
        ranked = filter_and_sort_results(
            filtered_raw,
            exclude_keywords=exclude_list,
            prefer_pack=False,
            default_season=s_num,
            media_type=mt,
            sort_by_activity=is_single_film,
        )

        # Live BEP-15 UDP seeder verification (movies & TV): overwrite frozen DHT seeders with real peers.
        if mt in ("movie", "tv") and ranked:
            live_scrape_unavailable = False
            hash_queues_by_indexer: dict[str, list[str]] = {}
            global_seen_hash: set[str] = set()
            for r in ranked:
                h = str(r.info_hash or "").strip().lower()
                if not _HEX40_RE.match(h) or h in global_seen_hash:
                    continue
                global_seen_hash.add(h)
                key = str(r.indexer_id or r.indexer_name or "0")
                hash_queues_by_indexer.setdefault(key, []).append(h)
            queues = list(hash_queues_by_indexer.values())
            candidates: list[str] = []
            while len(candidates) < 60 and any(queues):
                progressed = False
                for q in queues:
                    if q and len(candidates) < 60:
                        candidates.append(q.pop(0))
                        progressed = True
                if not progressed:
                    break
            if candidates:
                live_map, responded = scrape_live_peers(candidates)
                if responded > 0:
                    for r in ranked:
                        h = str(r.info_hash or "").strip().lower()
                        if not _HEX40_RE.match(h) or h not in live_map:
                            continue
                        live_seeders, live_leechers = live_map[h]
                        idx_low = (r.indexer_name or "").lower()
                        is_stale_dht = any(k in idx_low for k in _STALE_DHT_MARKERS)
                        if is_stale_dht:
                            r.seeders = int(live_seeders)
                            r.leechers = int(live_leechers)
                            r.live_verified = bool(int(live_seeders) > 0)
                        elif int(live_seeders) > 0:
                            r.seeders = max(int(live_seeders), int(r.seeders or 0))
                            r.leechers = max(int(live_leechers), int(r.leechers or 0))
                            r.live_verified = True
                else:
                    live_scrape_unavailable = True
                ranked = filter_and_sort_results(
                    ranked,
                    exclude_keywords=exclude_list,
                    prefer_pack=False,
                    default_season=s_num,
                    media_type=mt,
                    sort_by_activity=is_single_film,
                    live_scrape_unavailable=live_scrape_unavailable,
                )

        # Strict Season & Absolute-Episode Alignment for TV & Anime Series
        if not is_single_film:
            aligned: list[TorrentResult] = []
            for r in ranked:
                from_mikan_verified = (r.indexer_name == "Mikan 番剧页")
                s_range = extract_season_range(r.title)
                if s_range is not None:
                    if not (s_range[0] <= s_num <= s_range[1]):
                        continue
                    r.season = s_num
                    aligned.append(r)
                    continue

                exp_s = extract_explicit_season(r.title)
                ep = r.episode

                if mt == "tv":
                    if exp_s is not None and exp_s != s_num:
                        continue
                    if s_num > 1 and exp_s is None and r.season != s_num:
                        continue
                    r.season = s_num
                    aligned.append(r)
                    continue

                # Anime TV / OVA alignment
                if not from_mikan_verified:
                    # Allow TMDB-merged S01 absolute numbering (e.g. S01E52 for S3 with offset=48)
                    is_abs_s1 = (
                        s_num > 1
                        and exp_s == 1
                        and ep_off > 0
                        and ep is not None
                        and ep_off < ep <= ep_off + (ep_cnt or 30) + 2
                    )
                    if exp_s is not None and exp_s != s_num and not is_abs_s1:
                        continue

                if r.is_pack:
                    pr = extract_pack_ep_range(r.title)
                    if not from_mikan_verified and pr is not None:
                        # Strict Season 1 boundary: never let S2 packs like [29-38] leak into 28-ep Season 1!
                        if s_num == 1 and ep_cnt > 0 and pr[0] > ep_cnt:
                            continue
                        if s_num > 1 and ep_off > 0 and pr[1] <= ep_off and exp_s != s_num:
                            continue
                    r.season = s_num
                    if s_num > 1 and ep_off > 0 and pr is not None and pr[0] > ep_off:
                        r.episode_offset = -ep_off
                    aligned.append(r)
                    continue

                if ep is not None and ep > 0:
                    if s_num == 1 and ep_cnt > 0 and ep > ep_cnt + 2:
                        if not from_mikan_verified:
                            continue
                    elif s_num > 1 and ep_off > 0:
                        upper_abs = ep_off + (ep_cnt or 30) + 2
                        upper_rel = (ep_cnt or 30) + 2
                        if ep_off < ep <= upper_abs:
                            # Absolute-numbered episode belonging to this season -> remap to relative SxxExx + offset
                            r.episode = ep - ep_off
                            r.episode_offset = -ep_off
                            r.season = s_num
                            aligned.append(r)
                            continue
                        elif 1 <= ep <= upper_rel and (from_mikan_verified or exp_s == s_num):
                            r.season = s_num
                            r.episode_offset = 0
                            aligned.append(r)
                            continue
                        else:
                            # Episode falls in another season's range (e.g. S1/S2 ep when searching S3)
                            continue
                elif not from_mikan_verified and s_num > 1 and exp_s != s_num:
                    continue

                r.season = s_num
                aligned.append(r)

            # Auto-infer absolute-episode offset for Bangumi Season 2+ entries (when ep_off==0, e.g. Apothecary S3 E49..E60 -> E01..E12)
            if mt == "anime" and s_num > 1 and ep_off == 0 and ep_cnt > 0 and aligned:
                inferred_off = 0
                # 1. Exact proof from any dual-numbered title like [01(49)] or [12(60)]
                dual_offs = [d for r in aligned if (d := extract_dual_ep_offset(r.title)) is not None and d > 0]
                if dual_offs:
                    inferred_off = max(set(dual_offs), key=dual_offs.count)
                else:
                    # 2. Infer from verified absolute-episode cluster above single-season ep_cnt
                    abs_candidates = sorted(
                        {int(r.episode) for r in aligned if not r.is_pack and isinstance(r.episode, int) and r.episode > ep_cnt}
                    )
                    if abs_candidates:
                        min_a, max_a = abs_candidates[0], abs_candidates[-1]
                        if (max_a - min_a) <= max(ep_cnt + 4, 28):
                            inferred_off = min_a - 1

                if inferred_off > 0:
                    upper_abs = inferred_off + ep_cnt + 2
                    for r in aligned:
                        if not r.is_pack and isinstance(r.episode, int) and inferred_off < r.episode <= upper_abs:
                            r.episode = r.episode - inferred_off
                            r.episode_offset = -inferred_off
                        elif r.is_pack:
                            pr = extract_pack_ep_range(r.title)
                            if pr is not None and pr[0] > inferred_off:
                                r.episode_offset = -inferred_off

            ranked = aligned

        res_dicts = [r.to_dict() for r in ranked]
        groups = group_results_by_subgroup(res_dicts)
        if mikan_subgroup_rss:
            for g in groups:
                sg_l = str(g.get("subgroup") or "").strip().lower()
                if sg_l and sg_l in mikan_subgroup_rss:
                    g["rss_url"] = mikan_subgroup_rss[sg_l]
        msg = ""
        if not res_dicts:
            if is_single_film:
                msg = f"未找到与「{t_cn}」({yr or '不限年份'}) 匹配的种子资源，可尝试订阅出源自动蹲守。"
            else:
                msg = f"未找到「{base_cn}」第 {s_num} 季的匹配资源，可切换季号或稍后再试。"
        return {
            "results": res_dicts,
            "groups": groups,
            "stats": list(stats_map.values()),
            "queries": queries,
            "message": msg,
        }

    @staticmethod
    def _fetch_mikan_bangumi_complete(
        query: str,
        *,
        season: int = 1,
        anime_kind: str = "tv",
        proxy_url: str = "",
    ) -> tuple[list[TorrentResult], dict[str, str]]:
        """Season-accurate Mikan Bangumi lookup: matches the exact season's bangumiId, subgroup RSS links & full episode table."""
        import re
        import urllib.parse
        from lxml import html as lxml_html
        from app.core.http_client import http_request
        from app.indexers.base import parse_size_bytes
        from app.organizer.parser import extract_explicit_season

        q = (query or "").strip()
        if not q:
            return [], {}
        s_target = max(1, int(season or 1))
        mikan_base = "https://mikanani.me"
        _CN_NUMS = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九", 10: "十"}

        def _search_mikan_candidates(q_str: str) -> list[tuple[str, str]]:
            search_url = f"{mikan_base}/Home/Search?searchstr={urllib.parse.quote(q_str)}"
            resp = http_request(search_url, proxy_url=proxy_url, timeout=10)
            doc = lxml_html.fromstring(resp.text())
            out: list[tuple[str, str]] = []
            seen: set[str] = set()
            for node in doc.xpath("//ul[contains(@class,'an-ul')]//li | //div[contains(@class,'an-box')]"):
                hrefs = node.xpath(".//a[contains(@href, '/Home/Bangumi/')]/@href")
                if not hrefs:
                    continue
                m = re.search(r"/Home/Bangumi/(\d+)", hrefs[0])
                if not m or m.group(1) in seen:
                    continue
                seen.add(m.group(1))
                txts = [t.strip() for t in node.xpath(".//div[contains(@class,'an-text')]//text() | .//a[contains(@href, '/Home/Bangumi/')]//text()") if t.strip()]
                out.append((m.group(1), " ".join(txts)))
            if not out:
                for a in doc.xpath("//a[contains(@href, '/Home/Bangumi/')]"):
                    m = re.search(r"/Home/Bangumi/(\d+)", a.attrib.get("href", ""))
                    if not m or m.group(1) in seen:
                        continue
                    seen.add(m.group(1))
                    txt = ("".join(a.itertext()) or a.attrib.get("title") or "").strip()
                    out.append((m.group(1), txt))
            return out

        candidates = _search_mikan_candidates(q)
        if s_target > 1:
            q_s = f"{q} 第{_CN_NUMS.get(s_target, str(s_target))}季"
            try:
                for bid, btitle in _search_mikan_candidates(q_s):
                    if all(bid != x[0] for x in candidates):
                        candidates.append((bid, btitle))
            except Exception:
                pass
        if not candidates:
            return [], {}

        # Strictly select the Mikan Bangumi entry matching requested season (never pick S3 when user wants S1/S2!)
        q_norm = re.sub(r"[\s·:：!！?？\-_]+", "", q.lower())
        best_bid = ""
        best_score = -1
        for bid, btitle in candidates:
            bt_low = btitle.lower()
            is_film_entry = any(k in bt_low for k in ("剧场版", "劇場版", "movie", "电影版"))
            is_ova_entry = any(k in bt_low for k in ("ova", "oad", "总集篇", "總集篇", "特别篇", "特別篇"))
            if anime_kind == "tv" and (is_film_entry or is_ova_entry):
                continue
            entry_s = extract_explicit_season(btitle) or 1
            if entry_s != s_target:
                continue
            bt_norm = re.sub(r"[\s·:：!！?？\-_]+", "", bt_low)
            score = 10
            if q_norm and q_norm in bt_norm:
                score += 20
            # Prefer exact base title match (shorter extra suffix)
            score -= min(15, abs(len(bt_norm) - len(q_norm)) // 3)
            if score > best_score:
                best_score = score
                best_bid = bid

        if not best_bid:
            return [], {}

        page_resp = http_request(f"{mikan_base}/Home/Bangumi/{best_bid}", proxy_url=proxy_url, timeout=10)
        pdoc = lxml_html.fromstring(page_resp.text())

        subgroup_rss: dict[str, str] = {}
        items: list[TorrentResult] = []
        sg_headers = pdoc.xpath("//div[contains(@class, 'subgroup-text')]")
        for hdr in sg_headers:
            a_texts = [t.strip() for t in hdr.xpath("./a[1]//text()") if t.strip()]
            sg_name = a_texts[0] if a_texts else ""
            if not sg_name:
                raw_txts = [t.strip() for t in hdr.xpath(".//text()") if t.strip() and t.strip() not in ("订阅", "RSS")]
                sg_name = raw_txts[0] if raw_txts else ""
            rss_hrefs = hdr.xpath(".//a[contains(@href, '/RSS/Bangumi')]/@href")
            if sg_name and rss_hrefs:
                subgroup_rss[sg_name.lower()] = urllib.parse.urljoin(mikan_base, rss_hrefs[0])

            tables = hdr.xpath("following-sibling::div[contains(@class, 'episode-table')][1]//table | following-sibling::table[1]")
            if not tables:
                continue
            for tr in tables[0].xpath(".//tbody/tr"):
                tds = tr.xpath("./td")
                if len(tds) < 3:
                    continue
                magnet_a = (
                    tr.xpath(".//a[contains(@class, 'js-magnet')]/@data-clipboard-text")
                    or tr.xpath(".//input[contains(@class, 'js-episode-select')]/@data-magnet")
                )
                torrent_a = tr.xpath(".//a[contains(@href, '/Download/')]/@href")
                title_a = tr.xpath(".//a[contains(@class, 'magnet-link-wrap')]/text()")
                title = (title_a[0] if title_a else "".join(tds[1].itertext())).strip()
                if not title:
                    continue
                size_bytes = 0
                for td in tds:
                    cand_sz = parse_size_bytes("".join(td.itertext()).strip())
                    if cand_sz >= 1024 * 1024:
                        size_bytes = cand_sz
                        break
                dl_url = urllib.parse.urljoin(mikan_base, torrent_a[0]) if torrent_a else ""
                mag_url = magnet_a[0].strip() if magnet_a else ""
                items.append(
                    TorrentResult(
                        title=title,
                        download_url=dl_url,
                        magnet_url=mag_url,
                        size_bytes=size_bytes,
                        indexer_id=0,
                        indexer_name="Mikan 番剧页",
                        category="anime",
                        subgroup=sg_name,
                    )
                )
        return items, subgroup_rss
