# -*- coding: utf-8 -*-
"""Declarative YAML indexer engine (Cardigann-inspired) supporting HTML, JSON, and XML/RSS sites."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
from typing import Any

import yaml
from lxml import etree, html as lxml_html

from app.core.http_client import HttpError, HttpResponse, http_request
from app.core.trackers import enrich_magnet_with_trackers
from app.indexers.base import (
    BaseIndexer,
    IndexerError,
    TorrentResult,
    parse_int,
    parse_pub_timestamp,
    parse_size_bytes,
)

# Known mirror domains for sites that frequently redirect, rotate domains, or rate-limit
_KNOWN_MIRRORS: dict[str, list[str]] = {
    "solidtorrents.to": [
        "https://bitsearch.eu",
        "https://solidtorrents.eu",
        "https://bitsearch.to",
        "https://solidtorrents.to",
    ],
    "solidtorrents.eu": [
        "https://solidtorrents.eu",
        "https://bitsearch.eu",
        "https://bitsearch.to",
    ],
    "bitsearch.to": [
        "https://bitsearch.eu",
        "https://solidtorrents.eu",
        "https://bitsearch.to",
    ],
    "bitsearch.eu": [
        "https://bitsearch.eu",
        "https://solidtorrents.eu",
        "https://bitsearch.to",
    ],
}

_CF_MARKERS = (
    "cf-browser-verification",
    "just a moment",
    "challenge-platform",
    "attention required! | cloudflare",
    "error code: 1015",
    "checking your browser",
)

_DUMMY_HASH = "0" * 40
_RES_TOKEN_RE = re.compile(
    r"\s*[\[\(]?\s*(?<![A-Za-z0-9])(?:480p|720p|1080p|1080i|2160p|4k|uhd)(?![A-Za-z0-9])\s*[\]\)]?",
    re.I,
)
_YTS_BRACKET_RE = re.compile(r"\s*\[(?:yts(?:\.mx|\.lt|\.ag)?|yify)\]", re.I)

_HOST_CIRCUIT: dict[str, tuple[int, float]] = {}
_HOST_CIRCUIT_LOCK = threading.Lock()
_HOST_CIRCUIT_THRESHOLD = 2
_HOST_CIRCUIT_OPEN_SECONDS = 900.0


def _host_key(url: str) -> str:
    return (urllib.parse.urlsplit(str(url or "")).netloc or str(url or "")).strip().lower()


def _host_circuit_is_open(url: str) -> bool:
    key = _host_key(url)
    if not key:
        return False
    now = time.monotonic()
    with _HOST_CIRCUIT_LOCK:
        rec = _HOST_CIRCUIT.get(key)
        if not rec:
            return False
        _, open_until = rec
        if open_until > now:
            return True
        if open_until > 0:
            _HOST_CIRCUIT.pop(key, None)
        return False


def _record_host_success(url: str) -> None:
    key = _host_key(url)
    if not key:
        return
    with _HOST_CIRCUIT_LOCK:
        _HOST_CIRCUIT.pop(key, None)


def _record_host_failure(url: str) -> None:
    key = _host_key(url)
    if not key:
        return
    now = time.monotonic()
    with _HOST_CIRCUIT_LOCK:
        prev = _HOST_CIRCUIT.get(key)
        fails = (int(prev[0]) if prev else 0) + 1
        open_until = now + _HOST_CIRCUIT_OPEN_SECONDS if fails >= _HOST_CIRCUIT_THRESHOLD else 0.0
        _HOST_CIRCUIT[key] = (fails, open_until)


def _is_circuit_breaker_error(exc: Exception) -> bool:
    if isinstance(exc, HttpError):
        return int(getattr(exc, "status", 0) or 0) not in (403, 404)
    if isinstance(exc, IndexerError):
        msg = str(exc).lower()
        if any(k in msg for k in ("html", "cloudflare", "非标准 json", "http 403")):
            return False
        return True
    return True


def _allows_html_fallback(exc: Exception) -> bool:
    if isinstance(exc, HttpError) and int(getattr(exc, "status", 0) or 0) == 403:
        return True
    msg = str(exc).lower()
    return "html" in msg or "cloudflare" in msg or "403" in msg


def _normalize_imdb_values(imdb_id: str) -> tuple[str, str]:
    raw = str(imdb_id or "").strip()
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return "", ""
    if re.fullmatch(r"tt\d+", raw, re.I):
        imdb_value = "tt" + digits
    else:
        imdb_value = "tt" + digits
    return imdb_value, digits.zfill(7)


def _has_unresolved_imdb_placeholder(raw: Any, imdb_value: str, imdb_num: str) -> bool:
    s = str(raw)
    return ("{imdb_id}" in s and not imdb_value) or ("{imdb_num}" in s and not imdb_num)


def _contains_imdb_placeholder(obj: Any) -> bool:
    if isinstance(obj, str):
        return "{imdb_id}" in obj or "{imdb_num}" in obj
    if isinstance(obj, dict):
        return any(_contains_imdb_placeholder(k) or _contains_imdb_placeholder(v) for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return any(_contains_imdb_placeholder(v) for v in obj)
    return False


def _template_needs_imdb(search_cfg: dict[str, Any]) -> bool:
    for key in ("path", "params", "inputs", "body"):
        if _contains_imdb_placeholder(search_cfg.get(key)):
            return True
    return False


def _rule_path(rule: Any) -> str:
    if isinstance(rule, str):
        return rule.strip()
    if isinstance(rule, dict):
        return str(rule.get("path") or rule.get("selector") or "").strip()
    return ""


def _resolve_json_path(row: Any, path: str, sub_row: Any = None, expand_prefix: str = "") -> Any:
    if sub_row is not None and expand_prefix:
        m = re.match(rf"^{re.escape(expand_prefix)}\.\d+\.(.+)$", path)
        if m:
            return _json_path_get(sub_row, m.group(1))
    val = _json_path_get(row, path)
    if val is None and sub_row is not None:
        val = _json_path_get(sub_row, path)
    return val


def _is_dummy_row(title: str, info_hash: str) -> bool:
    return (
        str(info_hash or "").strip().lower() == _DUMMY_HASH
        or str(title or "").strip().lower() == "no results returned"
    )


def _looks_like_html_or_cf(text: str) -> tuple[bool, bool]:
    """Return (is_html, is_cloudflare_or_waf)."""
    s = (text or "").lstrip()
    low = s[:2000].lower()
    is_cf = any(m in low for m in _CF_MARKERS)
    is_html = s.startswith("<") and ("<html" in low or "<!doctype" in low or "<head" in low or "<body" in low)
    return is_html, is_cf


def _candidate_base_urls(primary: str, spec: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    host = urllib.parse.urlsplit(primary).netloc.lower()
    if host in _KNOWN_MIRRORS:
        urls.extend(_KNOWN_MIRRORS[host])
    urls.append(primary)
    for key in ("fallback_urls", "links"):
        extra = spec.get(key)
        if isinstance(extra, list):
            for u in extra:
                su = str(u or "").strip().rstrip("/")
                if su:
                    urls.append(su)
    dedup: list[str] = []
    for u in urls:
        clean = u.strip().rstrip("/")
        if clean and clean not in dedup:
            dedup.append(clean)
    return dedup


def _is_bitsearch_family(url: str) -> bool:
    host = urllib.parse.urlsplit(url).netloc.lower()
    return "solidtorrents." in host or "bitsearch." in host


def _css_to_xpath(sel: str) -> str:
    """Lightweight CSS selector -> XPath translator (also passes through 'xpath:' verbatim)."""
    s = (sel or "").strip()
    if not s:
        return "."
    if s.startswith("xpath:"):
        return s[6:].strip()
    if s.startswith("/") or s.startswith("./") or s.startswith(".//"):
        return s

    # Handle comma-separated selectors
    if "," in s:
        return " | ".join(_css_to_xpath(part) for part in s.split(",") if part.strip())

    tokens = re.split(r"\s*(>)\s*|\s+", s)
    parts: list[str] = []
    axis = ".//"
    for tok in tokens:
        if not tok:
            continue
        if tok == ">":
            axis = "./" if not parts else "/"
            continue
        expr = _simple_selector_to_xpath(tok)
        if not parts:
            parts.append(axis + expr)
        else:
            joiner = "/" if axis == "/" else "//"
            parts.append(joiner + expr)
        axis = "//"
    return "".join(parts) if parts else "."


def _simple_selector_to_xpath(token: str) -> str:
    # Extract :nth-child(n)
    nth_pred = ""
    m_nth = re.search(r":nth-child\((\d+)\)", token)
    if m_nth:
        nth_pred = f"[{m_nth.group(1)}]"
        token = token[: m_nth.start()] + token[m_nth.end() :]

    # Extract attribute selectors [attr], [attr='v'], [attr*='v'], [attr^='v'], [attr$='v']
    attr_preds: list[str] = []
    for m in re.finditer(r"\[([a-zA-Z0-9_:-]+)(?:([*^$]?)=['\"]?([^'\"\]]+)['\"]?)?\]", token):
        aname, op, aval = m.group(1), m.group(2), m.group(3)
        if op is None:
            attr_preds.append(f"[@{aname}]")
        elif op == "":
            attr_preds.append(f"[@{aname}='{aval}']")
        elif op == "*":
            attr_preds.append(f"[contains(@{aname},'{aval}')]")
        elif op == "^":
            attr_preds.append(f"[starts-with(@{aname},'{aval}')]")
        elif op == "$":
            attr_preds.append(
                f"[substring(@{aname}, string-length(@{aname}) - string-length('{aval}') + 1) = '{aval}']"
            )
    token = re.sub(r"\[[^\]]+\]", "", token)

    # Extract tag, #id, .class
    tag = "*"
    preds: list[str] = []
    m_tag = re.match(r"^([a-zA-Z0-9_-]+)", token)
    if m_tag:
        tag = m_tag.group(1)
        token = token[m_tag.end() :]
    for m_id in re.finditer(r"#([a-zA-Z0-9_-]+)", token):
        preds.append(f"[@id='{m_id.group(1)}']")
    for m_cls in re.finditer(r"\.([a-zA-Z0-9_-]+)", token):
        preds.append(f"[contains(concat(' ', normalize-space(@class), ' '), ' {m_cls.group(1)} ')]")

    return tag + "".join(preds) + "".join(attr_preds) + nth_pred


def _json_path_get(obj: Any, path: str) -> Any:
    if not path:
        return obj
    cur = obj
    for seg in path.split("."):
        if cur is None:
            return None
        if isinstance(cur, dict):
            cur = cur.get(seg)
        elif isinstance(cur, list) and seg.isdigit():
            idx = int(seg)
            cur = cur[idx] if 0 <= idx < len(cur) else None
        else:
            return None
    return cur


def _apply_filters(val: str, filters: Any) -> str:
    out = val
    if not isinstance(filters, list):
        return out
    for f in filters:
        if not isinstance(f, dict):
            continue
        name = str(f.get("name") or "").lower()
        args = f.get("args")
        if name == "trim":
            out = out.strip()
        elif name == "prepend" and args is not None:
            out = str(args) + out
        elif name == "append" and args is not None:
            out = out + str(args)
        elif name == "replace" and isinstance(args, list) and len(args) >= 2:
            out = out.replace(str(args[0]), str(args[1]))
        elif name == "re_replace" and isinstance(args, list) and len(args) >= 2:
            out = re.sub(str(args[0]), str(args[1]), out)
    return out


def validate_yaml_definition(yaml_text: str) -> dict[str, Any]:
    if not yaml_text or not yaml_text.strip():
        raise IndexerError("YAML 规则内容不能为空")
    try:
        spec = yaml.safe_load(yaml_text)
    except Exception as e:
        raise IndexerError(f"YAML 语法错误: {e}")
    if not isinstance(spec, dict):
        raise IndexerError("YAML 根节点必须为映射对象")
    if not isinstance(spec.get("search"), dict):
        raise IndexerError("YAML 缺少 search 配置节点")
    if not isinstance(spec.get("fields"), dict) or "title" not in spec["fields"]:
        raise IndexerError("YAML 缺少 fields.title 提取规则")
    return spec


class YamlIndexer(BaseIndexer):
    """Executes user-supplied declarative YAML definitions against HTML, JSON, or XML sites."""

    def _load_spec(self) -> dict[str, Any]:
        return validate_yaml_definition(str(self.config.get("yaml_content") or ""))

    def _build_request(
        self,
        base_url: str,
        search_cfg: dict[str, Any],
        mode: str,
        q: str,
        cat_val: str,
        imdb_id: str = "",
    ) -> tuple[str, str, dict[str, str] | None, bytes | None, Any, dict[str, str]]:
        q_enc = urllib.parse.quote(q)
        imdb_value, imdb_num = _normalize_imdb_values(imdb_id)

        def _subst(raw: Any) -> str:
            return (
                str(raw)
                .replace("{query_encoded}", q_enc)
                .replace("{query}", q)
                .replace("{category}", cat_val)
                .replace("{imdb_id}", imdb_value)
                .replace("{imdb_num}", imdb_num)
            )

        path = _subst(search_cfg.get("path") or "/")
        url = path if path.startswith(("http://", "https://")) else f"{base_url}/{path.lstrip('/')}"
        method = str(search_cfg.get("method") or "GET").upper()
        raw_params = search_cfg.get("params") or search_cfg.get("inputs") or {}
        params: dict[str, str] = {}
        if isinstance(raw_params, dict):
            for k, v in raw_params.items():
                if _has_unresolved_imdb_placeholder(v, imdb_value, imdb_num):
                    continue
                params[str(k)] = _subst(v)
        headers = dict(search_cfg.get("headers")) if isinstance(search_cfg.get("headers"), dict) else {}

        if mode == "json":
            headers.setdefault("Accept", "application/json, text/plain, */*")
        elif mode == "xml":
            headers.setdefault("Accept", "application/rss+xml, application/xml, text/xml, */*")
        else:
            headers.setdefault("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")
        headers.setdefault("Referer", f"{base_url}/")

        data_bytes = None
        json_body = None
        req_params: dict[str, str] | None = params
        if method == "POST":
            ctype = str(search_cfg.get("content_type") or "form").lower()
            raw_body = search_cfg.get("body")
            if ctype == "json" or isinstance(raw_body, dict):
                def _subst_obj(obj: Any) -> Any:
                    if isinstance(obj, str):
                        return _subst(obj)
                    if isinstance(obj, list):
                        return [_subst_obj(x) for x in obj]
                    if isinstance(obj, dict):
                        return {
                            k: _subst_obj(v)
                            for k, v in obj.items()
                            if not _has_unresolved_imdb_placeholder(v, imdb_value, imdb_num)
                        }
                    return obj

                json_body = _subst_obj(raw_body if isinstance(raw_body, dict) else params)
                req_params = None
            else:
                data_bytes = urllib.parse.urlencode(params).encode("utf-8")
                req_params = None
                headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

        return url, method, req_params, data_bytes, json_body, headers

    def _parse_bitsearch_html_fallback(
        self, base_url: str, q: str, media_type: str, limit: int, timeout: int | None = None
    ) -> list[TorrentResult]:
        """Fallback HTML scraper for SolidTorrents/Bitsearch when the JSON API returns HTML or rate-limits."""
        if not q:
            return []
        resp = http_request(
            f"{base_url}/search",
            params={"q": q},
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Referer": f"{base_url}/",
            },
            proxy_url=self.proxy_url,
            timeout=timeout if timeout is not None else self.timeout,
        )
        text = resp.text()
        _, is_cf = _looks_like_html_or_cf(text)
        if is_cf or not text.strip():
            return []
        doc = lxml_html.fromstring(text)
        results: list[TorrentResult] = []
        seen_hashes: set[str] = set()
        for mag_a in doc.xpath("//a[starts-with(@href, 'magnet:')]"):
            magnet = str(mag_a.attrib.get("href") or "").strip()
            m_hash = re.search(r"btih:([0-9a-fA-F]{32,40})", magnet)
            info_hash = m_hash.group(1).lower() if m_hash else ""
            if info_hash and info_hash in seen_hashes:
                continue
            card = mag_a.xpath("ancestor::*[self::div or self::li or self::tr][.//a[contains(@href, '/torrents/')]][1]")
            title = ""
            details = ""
            size_bytes = 0
            seeders = 0
            leechers = 0
            if card:
                c = card[0]
                t_links = c.xpath(".//a[contains(@href, '/torrents/')]")
                if t_links:
                    title = "".join(t_links[0].itertext()).strip()
                    details = self._resolve_url(base_url, str(t_links[0].attrib.get("href") or ""))
                card_txt = " ".join(t.strip() for t in c.itertext() if t.strip())
                size_bytes = parse_size_bytes(card_txt)
            if not title:
                m_dn = re.search(r"[?&]dn=([^&]+)", magnet)
                if m_dn:
                    title = urllib.parse.unquote_plus(m_dn.group(1)).strip()
            if not title:
                continue
            if info_hash:
                seen_hashes.add(info_hash)
            if magnet.lower().startswith("magnet:"):
                magnet = enrich_magnet_with_trackers(magnet, display_name=title)
            results.append(
                TorrentResult(
                    title=title,
                    download_url="",
                    magnet_url=magnet,
                    info_hash=info_hash,
                    details_url=details,
                    size_bytes=size_bytes,
                    seeders=seeders,
                    leechers=leechers,
                    published_at=0,
                    indexer_id=int(self.config.get("id") or 0),
                    indexer_name=str(self.config.get("name") or ""),
                    category=media_type,
                )
            )
            if len(results) >= limit:
                break
        return results

    def _decode_json_response(self, resp: HttpResponse) -> Any:
        raw_text = resp.text("utf-8").strip()
        if not raw_text:
            raise IndexerError("站点返回空响应，可能处于维护或限流状态")
        is_html, is_cf = _looks_like_html_or_cf(raw_text)
        if is_cf:
            raise IndexerError("站点触发 Cloudflare 防护或频率限制，请稍后重试")
        if is_html:
            raise IndexerError("站点返回 HTML 网页而非 JSON 接口数据（可能被拦截或接口已迁移）")
        try:
            return json.loads(raw_text)
        except Exception as e:
            snippet = raw_text[:80].replace("\n", " ")
            raise IndexerError(f"站点返回非标准 JSON 内容 ({snippet or e})")

    def search(
        self,
        query: str,
        media_type: str = "",
        limit: int = 50,
        *,
        imdb_id: str = "",
    ) -> list[TorrentResult]:
        spec = self._load_spec()
        primary_base = str(self.config.get("base_url") or spec.get("base_url") or "").strip().rstrip("/")
        if not primary_base:
            links = spec.get("links")
            if isinstance(links, list) and links:
                primary_base = str(links[0]).strip().rstrip("/")
        if not primary_base:
            raise IndexerError("未配置站点根地址 (base_url)")

        search_cfg = spec.get("search") or {}
        mode = str(spec.get("mode") or "html").lower()
        encoding = str(spec.get("encoding") or "")
        q = (query or "").strip()
        if _template_needs_imdb(search_cfg) and q and not _normalize_imdb_values(imdb_id)[0]:
            return []
        cat_map = search_cfg.get("category_map") or {}
        cat_val = str(cat_map.get(media_type, "")) if isinstance(cat_map, dict) else ""

        rows_cfg = spec.get("rows") or {}
        fields_cfg = spec.get("fields") or {}
        candidates = _candidate_base_urls(primary_base, spec)
        use_circuit = _is_bitsearch_family(primary_base)
        attempt_timeout = min(self.timeout, 7) if len(candidates) > 1 else self.timeout
        allow_html_fallback = False
        last_err: Exception | None = None

        for base_url in candidates:
            if use_circuit and _host_circuit_is_open(base_url):
                last_err = IndexerError(f"站点 {_host_key(base_url)} 连续失败，熔断跳过")
                continue
            url, method, req_params, data_bytes, json_body, headers = self._build_request(
                base_url, search_cfg, mode, q, cat_val, imdb_id=imdb_id
            )
            try:
                resp = http_request(
                    url,
                    method=method,
                    params=req_params,
                    data=data_bytes,
                    json_body=json_body,
                    headers=headers,
                    proxy_url=self.proxy_url,
                    timeout=attempt_timeout,
                )
                if use_circuit:
                    _record_host_success(base_url)
                if mode == "json":
                    data = self._decode_json_response(resp)
                    jpath = str(rows_cfg.get("json_path") or rows_cfg.get("selector") or "")
                    rows = _json_path_get(data, jpath) if jpath else data
                    if not isinstance(rows, list):
                        rows = []
                    results: list[TorrentResult] = []
                    for row in rows:
                        for item in self._expand_json_rows(
                            row, fields_cfg, rows_cfg, base_url, media_type
                        ):
                            if item:
                                results.append(item)
                            if len(results) >= limit:
                                break
                        if len(results) >= limit:
                            break
                    return results

                text = resp.text(encoding)
                if not text.strip():
                    raise IndexerError("站点返回空响应")
                _, is_cf = _looks_like_html_or_cf(text)
                if is_cf:
                    raise IndexerError("站点触发 Cloudflare 防护或频率限制，请稍后重试")

                if mode == "xml":
                    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
                    doc = etree.fromstring(resp.body, parser=parser)
                else:
                    doc = lxml_html.fromstring(text)

                row_sel = str(rows_cfg.get("selector") or "").strip()
                if not row_sel:
                    raise IndexerError("YAML 缺少 rows.selector 选择器")
                rows = doc.xpath(_css_to_xpath(row_sel))
                results = []
                for row in rows:
                    item = self._extract_elem_row(row, fields_cfg, base_url, media_type)
                    if item:
                        results.append(item)
                    if len(results) >= limit:
                        break
                return results
            except (HttpError, IndexerError) as e:
                last_err = e
                if _allows_html_fallback(e):
                    allow_html_fallback = True
                if use_circuit:
                    if _is_circuit_breaker_error(e):
                        _record_host_failure(base_url)
                    else:
                        _record_host_success(base_url)
                continue
            except Exception as e:
                last_err = IndexerError(str(e))
                if _allows_html_fallback(e):
                    allow_html_fallback = True
                if use_circuit and _is_circuit_breaker_error(e):
                    _record_host_failure(base_url)
                continue

        # HTML fallback for SolidTorrents/Bitsearch when JSON API mirrors all fail or return HTML
        if mode == "json" and _is_bitsearch_family(primary_base) and q and allow_html_fallback:
            for base_url in candidates[:2]:
                if use_circuit and _host_circuit_is_open(base_url):
                    continue
                try:
                    fb_items = self._parse_bitsearch_html_fallback(
                        base_url, q, media_type, limit, timeout=attempt_timeout
                    )
                    if fb_items:
                        if use_circuit:
                            _record_host_success(base_url)
                        return fb_items
                except Exception as e:
                    if use_circuit and _is_circuit_breaker_error(e):
                        _record_host_failure(base_url)
                    continue

        if last_err is not None:
            raise last_err
        return []

    def _extract_field_elem(self, row: Any, rule: Any) -> str:
        if isinstance(rule, str):
            rule = {"selector": rule}
        if not isinstance(rule, dict):
            return ""
        if "text" in rule and not rule.get("selector"):
            return str(rule["text"])
        sel = str(rule.get("selector") or "").strip()
        nodes = row.xpath(_css_to_xpath(sel)) if sel else [row]
        if not nodes:
            return ""
        node = nodes[0]
        attr = str(rule.get("attribute") or "").strip()
        if isinstance(node, str):
            val = node.strip()
        elif attr:
            val = str(node.attrib.get(attr) or "").strip()
        else:
            val = "".join(node.itertext()).strip()
        regex = str(rule.get("regex") or "").strip()
        if regex and val:
            m = re.search(regex, val)
            if m:
                val = m.group(1) if m.groups() else m.group(0)
        return _apply_filters(val, rule.get("filters"))

    def _extract_elem_row(
        self, row: Any, fields: dict[str, Any], base_url: str, media_type: str
    ) -> TorrentResult | None:
        title = self._extract_field_elem(row, fields.get("title")).strip()
        if not title:
            return None
        download = self._resolve_url(base_url, self._extract_field_elem(row, fields.get("download")))
        magnet = self._extract_field_elem(row, fields.get("magnet")).strip()
        details = self._resolve_url(base_url, self._extract_field_elem(row, fields.get("details")))
        size = parse_size_bytes(self._extract_field_elem(row, fields.get("size")))
        seeders = parse_int(self._extract_field_elem(row, fields.get("seeders")))
        leechers = parse_int(self._extract_field_elem(row, fields.get("leechers")))
        pub = parse_pub_timestamp(self._extract_field_elem(row, fields.get("date")))
        info_hash = self._extract_field_elem(row, fields.get("infohash")).strip().lower()
        if _is_dummy_row(title, info_hash):
            return None
        if download.lower().startswith("magnet:"):
            if not magnet:
                magnet = download
            download = ""
        if not magnet and re.fullmatch(r"[0-9a-f]{40}", info_hash):
            magnet = f"magnet:?xt=urn:btih:{info_hash}"
        if magnet.lower().startswith("magnet:"):
            magnet = enrich_magnet_with_trackers(magnet, display_name=title)
        return TorrentResult(
            title=title,
            download_url=download,
            magnet_url=magnet,
            info_hash=info_hash,
            details_url=details,
            size_bytes=size,
            seeders=seeders,
            leechers=leechers,
            published_at=pub,
            indexer_id=int(self.config.get("id") or 0),
            indexer_name=str(self.config.get("name") or ""),
            category=media_type,
        )

    def _extract_field_json(
        self,
        row: Any,
        rule: Any,
        *,
        sub_row: Any = None,
        expand_prefix: str = "",
    ) -> str:
        if isinstance(rule, str):
            rule = {"path": rule}
        if not isinstance(rule, dict):
            return ""
        path = str(rule.get("path") or rule.get("selector") or "").strip()
        raw = _resolve_json_path(row, path, sub_row=sub_row, expand_prefix=expand_prefix) if path else ""
        val = "" if raw is None else str(raw).strip()
        regex = str(rule.get("regex") or "").strip()
        if regex and val:
            m = re.search(regex, val)
            if m:
                val = m.group(1) if m.groups() else m.group(0)
        return _apply_filters(val, rule.get("filters"))

    def _build_expanded_title(self, base_title: str, sub_row: Any) -> str:
        """For YTS-style multi-torrent rows, rebuild title with sub-torrent quality/type so 1080P/2160P survive."""
        if not isinstance(sub_row, dict):
            return base_title
        quality = str(sub_row.get("quality") or "").strip()
        if not quality:
            return base_title
        typ = str(sub_row.get("type") or "").strip()
        cleaned = _RES_TOKEN_RE.sub(" ", base_title or "")
        cleaned = _YTS_BRACKET_RE.sub(" ", cleaned)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip() or (base_title or "").strip()
        extras = [quality]
        if typ and typ.lower() not in cleaned.lower():
            extras.append(typ)
        extras.append("YTS")
        return f"{cleaned} " + " ".join(f"[{e}]" for e in extras)

    def _expand_json_rows(
        self,
        row: Any,
        fields: dict[str, Any],
        rows_cfg: dict[str, Any],
        base_url: str,
        media_type: str,
    ) -> list[TorrentResult]:
        """Expand YTS-style rows whose torrent list contains multiple quality/type sub-torrents."""
        if not isinstance(row, dict):
            item = self._extract_json_row(row, fields, base_url, media_type)
            return [item] if item else []

        expand_path = str(rows_cfg.get("expand_path") or "").strip()
        if not expand_path:
            for rule in fields.values():
                path = _rule_path(rule)
                if not path:
                    continue
                m = re.match(r"^(.+)\.0\..+$", path)
                if not m:
                    continue
                prefix = m.group(1)
                if isinstance(_json_path_get(row, prefix), list):
                    expand_path = prefix
                    break

        if expand_path:
            subs = _json_path_get(row, expand_path)
            if isinstance(subs, list):
                out: list[TorrentResult] = []
                for sub in subs:
                    if not isinstance(sub, dict):
                        continue
                    item = self._extract_json_row(
                        row,
                        fields,
                        base_url,
                        media_type,
                        sub_row=sub,
                        expand_prefix=expand_path,
                    )
                    if item:
                        out.append(item)
                return out

        item = self._extract_json_row(row, fields, base_url, media_type)
        return [item] if item else []

    def _extract_json_row(
        self,
        row: Any,
        fields: dict[str, Any],
        base_url: str,
        media_type: str,
        *,
        sub_row: Any = None,
        expand_prefix: str = "",
    ) -> TorrentResult | None:
        title = self._extract_field_json(
            row, fields.get("title"), sub_row=sub_row, expand_prefix=expand_prefix
        ).strip()
        if not title:
            return None
        if sub_row is not None:
            title = self._build_expanded_title(title, sub_row)
        download = self._resolve_url(
            base_url,
            self._extract_field_json(row, fields.get("download"), sub_row=sub_row, expand_prefix=expand_prefix),
        )
        magnet = self._extract_field_json(
            row, fields.get("magnet"), sub_row=sub_row, expand_prefix=expand_prefix
        ).strip()
        details = self._resolve_url(
            base_url,
            self._extract_field_json(row, fields.get("details"), sub_row=sub_row, expand_prefix=expand_prefix),
        )
        size = parse_size_bytes(
            self._extract_field_json(row, fields.get("size"), sub_row=sub_row, expand_prefix=expand_prefix)
        )
        seeders = parse_int(
            self._extract_field_json(row, fields.get("seeders"), sub_row=sub_row, expand_prefix=expand_prefix)
        )
        leechers = parse_int(
            self._extract_field_json(row, fields.get("leechers"), sub_row=sub_row, expand_prefix=expand_prefix)
        )
        pub = parse_pub_timestamp(
            self._extract_field_json(row, fields.get("date"), sub_row=sub_row, expand_prefix=expand_prefix)
        )
        info_hash = self._extract_field_json(
            row, fields.get("infohash"), sub_row=sub_row, expand_prefix=expand_prefix
        ).strip().lower()
        if _is_dummy_row(title, info_hash):
            return None
        if download.lower().startswith("magnet:"):
            if not magnet:
                magnet = download
            download = ""
        if not magnet and re.fullmatch(r"[0-9a-f]{40}", info_hash):
            magnet = f"magnet:?xt=urn:btih:{info_hash}"
        if magnet.lower().startswith("magnet:"):
            magnet = enrich_magnet_with_trackers(magnet, display_name=title)
        return TorrentResult(
            title=title,
            download_url=download,
            magnet_url=magnet,
            info_hash=info_hash,
            details_url=details,
            size_bytes=size,
            seeders=seeders,
            leechers=leechers,
            published_at=pub,
            indexer_id=int(self.config.get("id") or 0),
            indexer_name=str(self.config.get("name") or ""),
            category=media_type,
        )

    @staticmethod
    def _resolve_url(base_url: str, href: str) -> str:
        s = (href or "").strip()
        if not s or s.startswith("magnet:"):
            return s
        return urllib.parse.urljoin(base_url + "/", s)
