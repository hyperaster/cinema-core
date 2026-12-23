# -*- coding: utf-8 -*-
"""Declarative YAML indexer engine (Cardigann-inspired) supporting HTML, JSON, and XML/RSS sites."""
from __future__ import annotations

import re
import urllib.parse
from typing import Any

import yaml
from lxml import etree, html as lxml_html

from app.core.http_client import http_request
from app.indexers.base import (
    BaseIndexer,
    IndexerError,
    TorrentResult,
    parse_int,
    parse_pub_timestamp,
    parse_size_bytes,
)

YAML_SPEC_GUIDE = """# CINEMA HUB 声明式站点规则语法说明
# mode 支持 html / json / xml，选择器支持常见 CSS 语法或以 xpath: 开头的原生 XPath。
name: 站点显示名
base_url: https://example.org
mode: html                  # html | json | xml
encoding: utf-8             # 可选，默认 utf-8
search:
  path: /search             # 支持 {query} / {query_encoded} 占位符
  method: GET               # GET | POST
  params:                   # 查询参数，支持 {query} 与 {category}
    q: "{query}"
  headers: {}               # 可选自定义请求头
  category_map:             # 按电影/剧集/动画映射站点分类参数
    movie: "movies"
    tv: "tv"
    anime: "anime"
rows:
  selector: "table.list tbody tr"   # html/xml 行选择器；json 模式用 json_path: "data.items"
fields:
  title:
    selector: "td.name a"
  download:
    selector: "a[href*='.torrent']"
    attribute: href
  magnet:
    selector: "a[href^='magnet:']"
    attribute: href
  details:
    selector: "td.name a"
    attribute: href
  size:
    selector: "td.size"
  seeders:
    selector: "td.seeders"
  leechers:
    selector: "td.leechers"
  date:
    selector: "td.date"
"""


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

    def search(self, query: str, media_type: str = "", limit: int = 50) -> list[TorrentResult]:
        spec = self._load_spec()
        base_url = str(self.config.get("base_url") or spec.get("base_url") or "").strip().rstrip("/")
        if not base_url:
            links = spec.get("links")
            if isinstance(links, list) and links:
                base_url = str(links[0]).strip().rstrip("/")
        if not base_url:
            raise IndexerError("未配置站点根地址 (base_url)")

        search_cfg = spec.get("search") or {}
        mode = str(spec.get("mode") or "html").lower()
        encoding = str(spec.get("encoding") or "")
        q = (query or "").strip()
        q_enc = urllib.parse.quote(q)
        cat_map = search_cfg.get("category_map") or {}
        cat_val = str(cat_map.get(media_type, "")) if isinstance(cat_map, dict) else ""

        def _subst(raw: Any) -> str:
            return (
                str(raw)
                .replace("{query_encoded}", q_enc)
                .replace("{query}", q)
                .replace("{category}", cat_val)
            )

        path = _subst(search_cfg.get("path") or "/")
        url = path if path.startswith(("http://", "https://")) else f"{base_url}/{path.lstrip('/')}"
        method = str(search_cfg.get("method") or "GET").upper()
        raw_params = search_cfg.get("params") or search_cfg.get("inputs") or {}
        params = {k: _subst(v) for k, v in raw_params.items()} if isinstance(raw_params, dict) else {}
        headers = search_cfg.get("headers") if isinstance(search_cfg.get("headers"), dict) else {}

        data_bytes = None
        json_body = None
        req_params = params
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
                        return {k: _subst_obj(v) for k, v in obj.items()}
                    return obj

                json_body = _subst_obj(raw_body if isinstance(raw_body, dict) else params)
                req_params = None
            else:
                data_bytes = urllib.parse.urlencode(params).encode("utf-8")
                req_params = None
                headers = dict(headers)
                headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

        resp = http_request(
            url,
            method=method,
            params=req_params,
            data=data_bytes,
            json_body=json_body,
            headers=headers,
            proxy_url=self.proxy_url,
            timeout=self.timeout,
        )

        rows_cfg = spec.get("rows") or {}
        fields_cfg = spec.get("fields") or {}
        results: list[TorrentResult] = []

        if mode == "json":
            data = resp.json()
            jpath = str(rows_cfg.get("json_path") or rows_cfg.get("selector") or "")
            rows = _json_path_get(data, jpath) if jpath else data
            if not isinstance(rows, list):
                rows = []
            for row in rows:
                item = self._extract_json_row(row, fields_cfg, base_url, media_type)
                if item:
                    results.append(item)
                if len(results) >= limit:
                    break
            return results

        if mode == "xml":
            parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
            doc = etree.fromstring(resp.body, parser=parser)
        else:
            doc = lxml_html.fromstring(resp.text(encoding))

        row_sel = str(rows_cfg.get("selector") or "").strip()
        if not row_sel:
            raise IndexerError("YAML 缺少 rows.selector 选择器")
        rows = doc.xpath(_css_to_xpath(row_sel))
        for row in rows:
            item = self._extract_elem_row(row, fields_cfg, base_url, media_type)
            if item:
                results.append(item)
            if len(results) >= limit:
                break
        return results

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
        if download.startswith("magnet:") and not magnet:
            magnet, download = download, ""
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

    def _extract_field_json(self, row: Any, rule: Any) -> str:
        if isinstance(rule, str):
            rule = {"path": rule}
        if not isinstance(rule, dict):
            return ""
        path = str(rule.get("path") or rule.get("selector") or "").strip()
        raw = _json_path_get(row, path) if path else ""
        val = "" if raw is None else str(raw).strip()
        regex = str(rule.get("regex") or "").strip()
        if regex and val:
            m = re.search(regex, val)
            if m:
                val = m.group(1) if m.groups() else m.group(0)
        return _apply_filters(val, rule.get("filters"))

    def _extract_json_row(
        self, row: Any, fields: dict[str, Any], base_url: str, media_type: str
    ) -> TorrentResult | None:
        title = self._extract_field_json(row, fields.get("title")).strip()
        if not title:
            return None
        download = self._resolve_url(base_url, self._extract_field_json(row, fields.get("download")))
        magnet = self._extract_field_json(row, fields.get("magnet")).strip()
        details = self._resolve_url(base_url, self._extract_field_json(row, fields.get("details")))
        size = parse_size_bytes(self._extract_field_json(row, fields.get("size")))
        seeders = parse_int(self._extract_field_json(row, fields.get("seeders")))
        leechers = parse_int(self._extract_field_json(row, fields.get("leechers")))
        pub = parse_pub_timestamp(self._extract_field_json(row, fields.get("date")))
        info_hash = self._extract_field_json(row, fields.get("infohash")).strip().lower()
        if not magnet and not download and re.fullmatch(r"[0-9a-f]{40}", info_hash):
            magnet = f"magnet:?xt=urn:btih:{info_hash}"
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
