# -*- coding: utf-8 -*-
"""Indexer registry: instantiates adapters, routes by media category, runs concurrent search & health tests."""
from __future__ import annotations

import html as _html
import inspect
import re
import time
import unicodedata
import urllib.parse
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
from app.metadata.bangumi import BangumiClient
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

_TRAD_SIMP_PAIRS = (
    "藥药 獨独 語语 亂乱 亞亚 頓顿 轉转 為为 嬌娇 弒弑 華华 麗丽 無无 雙双 錄录 蓮莲 進进 擊击 滅灭 劍剑 傳传 說说 學学 園园 戰战 記记 異异 "
    "劇剧 場场 編编 總总 動动 畫画 話话 國国 愛爱 戀恋 惡恶 靈灵 龍龙 鳳凤 風风 雲云 電电 視视 聽听 聲声 書书 點点 萬万 與与 從从 來来 "
    "這这 個个 們们 時时 間间 開开 關关 門门 問问 題题 後后 裡里 發发 現现 經经 過过 機机 體体 實实 當当 對对 會会 該该 讓让 給给 "
    "將将 還还 遠远 邊边 選选 達达 連连 運运 離离 難难 雜杂 極极 樂乐 樣样 標标 權权 歡欢 歸归 殘残 殺杀 氣气 決决 漢汉 溫温 滿满 "
    "熱热 獸兽 產产 監监 眾众 確确 禮礼 種种 稱称 穩稳 窮穷 競竞 筆笔 簡简 紅红 約约 級级 純纯 紙纸 組组 終终 結结 絕绝 統统 絲丝 綜综 "
    "綠绿 維维 網网 緊紧 線线 練练 織织 續续 羅罗 義义 習习 聖圣 聞闻 聯联 職职 勝胜 腦脑 臉脸 臨临 臺台 興兴 舉举 舊旧 艦舰 節节 "
    "範范 蒼苍 蘇苏 蘭兰 號号 處处 虛虚 蟲虫 衛卫 裝装 複复 襲袭 見见 規规 覺觉 觀观 觸触 計计 討讨 訓训 託托 許许 設设 訪访 評评 "
    "詞词 試试 詩诗 詳详 誇夸 認认 誕诞 誘诱 誠诚 誤误 誰谁 課课 調调 談谈 請请 論论 諸诸 諾诺 謀谋 謂谓 講讲 謝谢 證证 識识 譜谱 "
    "譯译 議议 護护 讀读 變变 讚赞 貝贝 貞贞 負负 財财 貢贡 貨货 貪贪 貫贯 責责 貴贵 買买 費费 貼贴 貿贸 賀贺 資资 賞赏 賢贤 賣卖 "
    "質质 賭赌 賴赖 賺赚 賽赛 贈赠 贊赞 贏赢 趕赶 趙赵 跡迹 躍跃 車车 軌轨 軍军 軒轩 軟软 輪轮 輕轻 載载 輝辉 輩辈 輸输 轟轰 辦办 "
    "辭辞 辯辩 農农 迴回 遊游 違违 遙遥 適适 遲迟 遷迁 遺遗 邏逻 鄉乡 鄰邻 醫医 釋释 針针 釣钓 鈴铃 鐵铁 銀银 銅铜 銘铭 銳锐 銷销 "
    "鎖锁 鋒锋 鋼钢 錢钱 錦锦 錯错 鍊链 鍋锅 鍵键 鍾钟 鎮镇 鏡镜 鐘钟 鑑鉴 長长 閃闪 閉闭 閒闲 閣阁 閥阀 閱阅 闇暗 闊阔 陽阳 陰阴 "
    "陣阵 階阶 陸陆 險险 隨随 隱隐 隻只 雞鸡 霧雾 靜静 韓韩 響响 頁页 頂顶 項项 順顺 須须 預预 領领 頭头 頻频 顆颗 額额 顏颜 願愿 "
    "顛颠 類类 顧顾 顯显 飄飘 飛飞 飯饭 飲饮 飾饰 飽饱 養养 館馆 馬马 駐驻 駕驾 騎骑 騙骗 騷骚 驅驱 驗验 驚惊 驛驿 髮发 鬥斗 鬧闹 "
    "鬱郁 魚鱼 魯鲁 鮮鲜 鳥鸟 鳴鸣 鴉鸦 鴨鸭 鴻鸿 鶴鹤 鷹鹰 麥麦 麵面 黃黄 黨党 齊齐 齋斋 齒齿 齡龄 龜龟 師师"
).split()
_TRAD_TO_SIMP_TABLE = str.maketrans({
    pair[0]: pair[1]
    for pair in _TRAD_SIMP_PAIRS
    if len(pair) == 2
})
_MIDDLE_DOT_RE = re.compile(r"[‧·・•･]")
_NON_MATCH_CHAR_RE = re.compile(r"[^0-9a-z\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")


def _normalize_cjk_match(s: str) -> str:
    """Normalize Traditional/Simplified CJK, full-width punctuation, and separators for title matching."""
    out = unicodedata.normalize("NFKC", _html.unescape(str(s or "")))
    out = out.translate(_TRAD_TO_SIMP_TABLE).lower()
    out = _MIDDLE_DOT_RE.sub("", out)
    out = _NON_MATCH_CHAR_RE.sub(" ", out)
    return re.sub(r"\s+", " ", out).strip()


def _derive_short_titles(s: str) -> list[str]:
    """Derive high-recall shorter query/matching titles from long CJK or subtitle-heavy titles."""
    raw = _html.unescape(str(s or "")).strip()
    if not raw:
        return []

    def _add(out: list[str], value: str) -> None:
        clean = re.sub(r"\s+", " ", str(value or "")).strip(" \t\r\n-—–:：~～、")
        if clean and clean not in out:
            out.append(clean)

    out: list[str] = []
    # Subtitles after these separators (or whitespace following a CJK title) are not search-core text.
    first = re.split(r"\s*(?:[:：～~、]|\s+-\s+)\s*", raw, maxsplit=1)[0].strip()
    if " " in first:
        head, _tail = first.split(None, 1)
        if _CJK_RE.search(head) and len(_CJK_RE.findall(head)) >= 2:
            first = head
    base = first.strip(" -—–·・‧:：~～、")
    if not base:
        return []

    cjk_count = len(_CJK_RE.findall(base))
    if cjk_count >= 14 and " " not in base:
        cut_pos = len(base)
        for marker in ("‧", "·", "・", "•", "转生", "轉生", "的"):
            idx = base.find(marker, 4)
            if idx >= 4:
                cut_pos = min(cut_pos, idx)
        core = base[:cut_pos].strip(" -—–·・‧:：~～、")
        m_core = re.match(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]{4,}", core)
        if m_core:
            lead = m_core.group(0)
            _add(out, lead[:4])
            if len(lead) > 4:
                _add(out, lead)
        _add(out, base)
        return out

    if _KANA_RE.search(base):
        first_seg = re.split(r"[‧·・•･]", base, maxsplit=1)[0].strip()
        m_lead = re.match(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]{4,}", first_seg)
        if m_lead:
            lead = m_lead.group(0)
            if lead != base:
                _add(out, lead)

    _add(out, base)
    return out


def _url_origin(url: str) -> str:
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return ""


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
        imdb_id: str = "",
        aliases: list[str] | None = None,
        custom_query: str = "",
        bgm_id: str = "",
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
        raw_tmdb_id = str(tmdb_id or "").strip()
        raw_imdb_id = str(imdb_id or "").strip()
        raw_bgm_id = str(bgm_id or "").strip()
        custom_q = str(custom_query or "").strip()
        alias_list: list[str] = []

        def _add_alias(raw_alias: Any) -> None:
            alias_s = str(raw_alias or "").strip()
            if alias_s and alias_s not in alias_list:
                alias_list.append(alias_s)

        if isinstance(aliases, str):
            _add_alias(aliases)
        elif isinstance(aliases, (list, tuple, set)):
            for a in aliases:
                _add_alias(a)

        # Resolve English release title / IMDb ID from TMDB when only a Chinese title/TMDB ID was supplied.
        if raw_tmdb_id and mt in ("movie", "tv"):
            tmdb_client: TmdbClient | None = None
            try:
                tmdb_client = TmdbClient(self.store)
            except Exception:
                tmdb_client = None
            if tmdb_client is not None and not t_en:
                try:
                    t_en = tmdb_client.resolve_english_title(mt, raw_tmdb_id).strip()
                except Exception:
                    t_en = ""
            if tmdb_client is not None and not raw_imdb_id:
                try:
                    resolve_imdb = getattr(tmdb_client, "resolve_imdb_id", None)
                    if callable(resolve_imdb):
                        raw_imdb_id = str(resolve_imdb(mt, raw_tmdb_id) or "").strip()
                except Exception:
                    raw_imdb_id = raw_imdb_id

        # Best-effort Bangumi hydration for aliases, English title, and cumulative season episode offset.
        if raw_bgm_id and mt == "anime" and (not alias_list or (s_num > 1 and ep_off == 0)):
            try:
                detail = BangumiClient(self.store).get_detail(raw_bgm_id)
                if isinstance(detail, dict):
                    detail_aliases = detail.get("aliases")
                    if isinstance(detail_aliases, str):
                        _add_alias(detail_aliases)
                    elif isinstance(detail_aliases, (list, tuple, set)):
                        for a in detail_aliases:
                            _add_alias(a)
                    if not t_en:
                        t_en = str(detail.get("english_title") or "").strip()
                    if s_num > 1 and ep_off == 0 and detail.get("season_episode_offset") is not None:
                        ep_off = max(0, int(detail.get("season_episode_offset") or 0))
            except Exception:
                pass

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

        def _contains_cjk(s: str) -> bool:
            return bool(_CJK_RE.search(s or ""))

        def _contains_kana(s: str) -> bool:
            return bool(_KANA_RE.search(s or ""))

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
            rt = _normalize_cjk_match(torrent_title)
            rt_compact = re.sub(r"\s+", "", rt)
            valid_vars: list[str] = []
            for raw_v in variants:
                v = _normalize_cjk_match(raw_v)
                if v and v not in valid_vars:
                    valid_vars.append(v)
            if not valid_vars:
                return True
            for v in valid_vars:
                v_compact = re.sub(r"\s+", "", v)
                if len(v_compact) >= 2 and v_compact in rt_compact:
                    return True
                toks = _variant_tokens(v)
                if not toks:
                    continue
                hits = sum(1 for tok in toks if (tok in rt or tok in rt_compact))
                needed = len(toks) if len(toks) <= 4 else math.ceil(len(toks) * 0.75)
                if hits >= needed:
                    return True
            return False

        # Build channel- & season-accurate search queries
        short_cn_titles = _derive_short_titles(base_cn)
        short_orig_titles = _derive_short_titles(base_orig)
        core_cn = (
            short_cn_titles[0]
            if len(base_cn) >= 14 and short_cn_titles
            else (base_cn or (short_cn_titles[0] if short_cn_titles else ""))
        )
        core_orig = short_orig_titles[0] if short_orig_titles else base_orig

        cn_aliases: list[str] = []
        ascii_aliases: list[str] = []
        jp_aliases: list[str] = []
        for alias_s in alias_list:
            for alias_cand in _derive_short_titles(alias_s):
                clean_alias = _clean_q(alias_cand)
                if not clean_alias:
                    continue
                if _is_ascii(clean_alias):
                    if clean_alias not in ascii_aliases:
                        ascii_aliases.append(clean_alias)
                elif _contains_kana(clean_alias):
                    if alias_cand not in jp_aliases:
                        jp_aliases.append(alias_cand)
                elif _contains_cjk(clean_alias):
                    if clean_alias not in cn_aliases:
                        cn_aliases.append(clean_alias)

        primary_norm = _normalize_cjk_match(core_cn or base_cn)
        base_norm = _normalize_cjk_match(base_cn)
        excluded_cn_norms = {primary_norm, base_norm, _normalize_cjk_match(t_cn)}
        alt_cn_alias = next(
            (a for a in cn_aliases if _normalize_cjk_match(a) not in excluded_cn_norms),
            "",
        )

        short_jp = ""
        jp_candidates: list[str] = []
        if base_orig and _contains_kana(base_orig):
            jp_candidates.extend(short_orig_titles)
        jp_candidates.extend(jp_aliases)
        for cand in jp_candidates:
            clean_cand = _clean_q(cand)
            if clean_cand and _normalize_cjk_match(clean_cand) not in ("", primary_norm):
                short_jp = clean_cand
                break

        ascii_alias = ascii_aliases[0] if ascii_aliases else ""
        en_candidate = t_en if _is_ascii(t_en) else (base_orig if _is_ascii(base_orig) else ascii_alias)
        anime_series = mt == "anime" and not is_single_film

        secondary_cjk = alt_cn_alias
        if not secondary_cjk and anime_series and len(base_cn) >= 14:
            if short_jp and _normalize_cjk_match(short_jp) != primary_norm:
                secondary_cjk = short_jp
            else:
                for cand in short_cn_titles[1:]:
                    if _normalize_cjk_match(cand) not in ("", primary_norm):
                        secondary_cjk = _clean_q(cand)
                        break

        queries: list[str] = []

        def _add_query(q: str) -> None:
            qs = str(q or "").strip()
            if qs and qs not in queries:
                queries.append(qs)

        if custom_q:
            _add_query(custom_q)
        elif is_single_film:
            if en_candidate:
                _add_query(f"{_clean_q(en_candidate)} {yr}".strip())
            _add_query(base_cn)
            _add_query(base_orig)
        elif mt == "tv":
            if en_candidate:
                _add_query(f"{_clean_q(en_candidate)} S{s_num:02d}")
            if base_cn:
                _add_query(f"{base_cn} 第{_CN_NUMS.get(s_num, str(s_num))}季" if s_num > 1 else base_cn)
                if s_num > 1 and not en_candidate:
                    _add_query(f"{base_cn} S{s_num:02d}")
            if base_orig and not _is_ascii(base_orig):
                _add_query(base_orig)
        elif anime_series:
            _add_query(core_cn or base_cn)
            if secondary_cjk:
                _add_query(secondary_cjk)
            if en_candidate:
                _add_query(_clean_q(en_candidate))
            elif base_orig:
                _add_query(core_orig or base_orig)
        else:
            _add_query(base_cn)
            _add_query(base_orig)

        if not custom_q:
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

        def _run_pair(
            cfg: dict[str, Any], q: str, job_imdb_id: str = ""
        ) -> tuple[dict[str, Any], list[TorrentResult]]:
            t0 = time.monotonic()
            try:
                adapter = build_adapter(cfg, proxy_url=proxy_url)
                search_kwargs: dict[str, Any] = {"media_type": mt, "limit": 80}
                if job_imdb_id:
                    supports_imdb = isinstance(adapter, YamlIndexer)
                    if not supports_imdb:
                        try:
                            sig = inspect.signature(adapter.search)
                            supports_imdb = "imdb_id" in sig.parameters or any(
                                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                            )
                        except Exception:
                            supports_imdb = False
                    if supports_imdb:
                        search_kwargs["imdb_id"] = job_imdb_id
                items = adapter.search(q, **search_kwargs)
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
                        "queries": [q],
                    },
                    items,
                )
            except Exception as e:
                ms = int((time.monotonic() - t0) * 1000)
                return (
                    {
                        "indexer_id": cfg["id"],
                        "indexer_name": cfg["name"],
                        "ok": False,
                        "count": 0,
                        "latency_ms": ms,
                        "error": str(e),
                        "queries": [q],
                    },
                    [],
                )

        # Smart routing: CJK queries hit CJK sites, ASCII/English queries hit international sites,
        # bilingual DHT crawlers query both; YTS query_term never gets a trailing release year.
        jobs: list[tuple[dict[str, Any], str, str]] = []
        q_cjk = next((q for q in queries if not _is_ascii(q)), "")
        q_ascii = next((q for q in queries if _is_ascii(q)), "")
        en_query = _clean_q(en_candidate) if en_candidate else ""
        cjk_secondary_used = 0
        for cfg in targets:
            url_blob = f"{cfg.get('base_url', '')} {cfg.get('rss_url', '')}".lower()
            blob = f"{cfg.get('name', '')} {url_blob}".lower()
            is_cjk_site = any(h in url_blob for h in _CJK_HOST_MARKERS)
            job_imdb = raw_imdb_id if raw_imdb_id and "eztv" in blob else ""
            if custom_q:
                jobs.append((cfg, custom_q, job_imdb))
                continue
            if anime_series:
                if is_cjk_site:
                    jobs.append((cfg, core_cn or queries[0], job_imdb))
                    if secondary_cjk and cjk_secondary_used < 2:
                        jobs.append((cfg, secondary_cjk, job_imdb))
                        cjk_secondary_used += 1
                else:
                    q_non_cjk = en_query or ascii_alias or core_orig or base_orig or queries[0]
                    jobs.append((cfg, q_non_cjk, job_imdb))
                continue
            if "nyaa" in url_blob and mt == "tv":
                nyaa_cjk = ""
                if base_cn and not _is_ascii(base_cn):
                    nyaa_cjk = _clean_q(base_cn)
                elif base_orig and not _is_ascii(base_orig):
                    nyaa_cjk = _clean_q(base_orig)
                q_send = nyaa_cjk or en_query or q_ascii or queries[0]
                jobs.append((cfg, q_send, job_imdb))
                continue
            # Movie / TV / Anime movie routing
            if is_cjk_site:
                jobs.append((cfg, q_cjk or queries[0], job_imdb))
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
                jobs.append((cfg, q_send, job_imdb))
                continue
            if any(k in blob for k in _DHT_CRAWLER_MARKERS):
                if q_cjk and q_ascii and q_cjk != q_ascii:
                    jobs.append((cfg, q_cjk, job_imdb))
                    jobs.append((cfg, q_ascii, job_imdb))
                else:
                    jobs.append((cfg, q_cjk or q_ascii or queries[0], job_imdb))
                continue
            if len(queries) == 1:
                jobs.append((cfg, queries[0], job_imdb))
            else:
                jobs.append((cfg, q_ascii or en_query or queries[0], job_imdb))

        with ThreadPoolExecutor(max_workers=min(10, len(jobs))) as pool:
            futs = [pool.submit(_run_pair, cfg, q, job_imdb) for cfg, q, job_imdb in jobs]
            for fut in as_completed(futs):
                st, items = fut.result()
                idx_id = st["indexer_id"]
                prev = stats_map.get(idx_id)
                if prev is None:
                    st_clean = dict(st)
                    st_clean["queries"] = list(st.get("queries") or [])
                    stats_map[idx_id] = st_clean
                else:
                    ok = bool(prev.get("ok") or st.get("ok"))
                    merged = dict(prev)
                    merged["ok"] = ok
                    merged["count"] = int(prev.get("count") or 0) + int(st.get("count") or 0)
                    merged["latency_ms"] = max(
                        int(prev.get("latency_ms") or 0), int(st.get("latency_ms") or 0)
                    )
                    merged["queries"] = list(prev.get("queries") or []) + list(st.get("queries") or [])
                    merged["error"] = "" if ok else (str(st.get("error") or "") or str(prev.get("error") or ""))
                    stats_map[idx_id] = merged
                raw_results.extend(items)

        # Season-accurate Mikan Bangumi lookup (strictly matches requested season, never grabs wrong season!)
        mikan_subgroup_rss: dict[str, str] = {}
        mikan_cfg = next(
            (
                c
                for c in targets
                if "mikan" in f"{c.get('name', '')} {c.get('base_url', '')} {c.get('rss_url', '')}".lower()
            ),
            None,
        )
        if mt == "anime" and not is_single_film and mikan_cfg is not None:
            try:
                mikan_base = (
                    _url_origin(str(mikan_cfg.get("base_url") or ""))
                    or _url_origin(str(mikan_cfg.get("rss_url") or ""))
                    or "https://mikanani.me"
                )
                if custom_q:
                    mikan_queries = [custom_q]
                else:
                    short_cn = core_cn or (short_cn_titles[0] if short_cn_titles else "")
                    mikan_queries = []
                    for mq in (short_cn, base_cn or t_cn, alt_cn_alias, short_jp):
                        mq = str(mq or "").strip()
                        if mq and mq not in mikan_queries:
                            mikan_queries.append(mq)
                mikan_items, mikan_subgroup_rss = self._fetch_mikan_bangumi_complete(
                    mikan_queries,
                    season=s_num,
                    anime_kind=anime_kind or "tv",
                    proxy_url=proxy_url,
                    mikan_base=mikan_base,
                )
                raw_results.extend(mikan_items)
            except Exception:
                pass

        title_variants: list[str] = []

        def _add_variant(v: str) -> None:
            sv = str(v or "").strip()
            if sv and sv not in title_variants:
                title_variants.append(sv)

        variant_seeds = [
            base_cn,
            base_orig,
            t_cn,
            t_orig,
            t_en,
            en_candidate,
            core_cn,
            core_orig,
            secondary_cjk,
            custom_q,
            *alias_list,
        ]
        for seed in variant_seeds:
            _add_variant(seed)
            for derived in _derive_short_titles(seed):
                _add_variant(derived)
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
                    if pr is not None:
                        # Strict Season 1 boundary: never let S2 packs like [29-38] leak into 28-ep Season 1!
                        if not from_mikan_verified and s_num == 1 and ep_cnt > 0 and pr[0] > ep_cnt:
                            continue
                        # Strict Season 2+ boundary: reject any pack that ends at/before the
                        # previous-season absolute episode offset (e.g. [25-48] or [01-24] while
                        # searching S3 with ep_off=48), regardless of indexer, unless the title
                        # explicitly names the requested season.
                        if s_num > 1 and ep_off > 0 and pr[1] <= ep_off and exp_s != s_num:
                            continue
                    elif not from_mikan_verified and s_num > 1 and ep_off > 0 and exp_s != s_num:
                        # Unparseable-range packs cannot be proven to belong to this season; on S2+
                        # alias searches (e.g. "药屋少女的呢喃 第三季" matching S2 packs) do not leak them.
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
        queries: str | list[str],
        *,
        season: int = 1,
        anime_kind: str = "tv",
        proxy_url: str = "",
        mikan_base: str = "",
    ) -> tuple[list[TorrentResult], dict[str, str]]:
        """Season-accurate Mikan Bangumi lookup: matches the exact season's bangumiId, subgroup RSS links & full episode table."""
        import re
        import urllib.parse
        from lxml import html as lxml_html
        from app.core.http_client import http_request
        from app.indexers.base import parse_size_bytes
        from app.organizer.parser import extract_explicit_season

        if isinstance(queries, str):
            query_items = [queries]
        elif isinstance(queries, (list, tuple)):
            query_items = list(queries)
        else:
            query_items = []
        query_list: list[str] = []
        for raw_query in query_items:
            q = str(raw_query or "").strip()
            if q and q not in query_list:
                query_list.append(q)
        if not query_list:
            return [], {}
        s_target = max(1, int(season or 1))
        mikan_base = _url_origin(mikan_base) or "https://mikanani.me"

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
                btitle = _html.unescape(" ".join(txts)).strip()
                out.append((m.group(1), btitle))
            if not out:
                for a in doc.xpath("//a[contains(@href, '/Home/Bangumi/')]"):
                    m = re.search(r"/Home/Bangumi/(\d+)", a.attrib.get("href", ""))
                    if not m or m.group(1) in seen:
                        continue
                    seen.add(m.group(1))
                    txt = _html.unescape(("".join(a.itertext()) or a.attrib.get("title") or "").strip())
                    out.append((m.group(1), txt))
            return out

        candidates: list[tuple[str, str]] = []
        matched_query = query_list[0]
        for q_candidate in query_list:
            try:
                found = _search_mikan_candidates(q_candidate)
            except Exception:
                found = []
            if found:
                candidates = found
                matched_query = q_candidate
                break
        if not candidates:
            return [], {}

        # Strictly select the Mikan Bangumi entry matching requested season (never pick S3 when user wants S1/S2!)
        q_norm = _normalize_cjk_match(matched_query)
        best_bid = ""
        best_score = -1
        for bid, btitle in candidates:
            btitle = _html.unescape(str(btitle or "")).strip()
            bt_low = btitle.lower()
            is_film_entry = any(k in bt_low for k in ("剧场版", "劇場版", "movie", "电影版"))
            is_ova_entry = any(k in bt_low for k in ("ova", "oad", "总集篇", "總集篇", "特别篇", "特別篇"))
            if anime_kind == "tv" and (is_film_entry or is_ova_entry):
                continue
            entry_s = extract_explicit_season(btitle) or 1
            if entry_s != s_target:
                continue
            bt_norm = _normalize_cjk_match(btitle)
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
            sg_name = _html.unescape(sg_name).strip()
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
                title = _html.unescape((title_a[0] if title_a else "".join(tds[1].itertext())).strip())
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
