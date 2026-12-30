# -*- coding: utf-8 -*-
"""Universal RSS / Atom adapter (compatible with Mikan, DMHY, Nyaa RSS and custom feeds)."""
from __future__ import annotations

import html as _html
import urllib.parse
from lxml import etree

from app.core.http_client import http_request
from app.indexers.base import (
    BaseIndexer,
    IndexerError,
    TorrentResult,
    parse_int,
    parse_pub_timestamp,
    parse_size_bytes,
)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _child_text(elem: etree._Element, names: tuple[str, ...]) -> str:
    for child in elem:
        if not isinstance(child.tag, str):
            continue
        if _local(child.tag) in names and child.text:
            return child.text.strip()
    return ""


def _unescape_html_entities(text: str, rounds: int = 3) -> str:
    s = text or ""
    for _ in range(max(1, rounds)):
        decoded = _html.unescape(s)
        if decoded == s:
            break
        s = decoded
    return s


def _trim_xml_prefix(raw: bytes) -> bytes:
    """Drop leading junk before the first XML/RSS/Atom root marker."""
    low = raw.lower()
    starts = [idx for idx in (low.find(b"<?xml"), low.find(b"<rss"), low.find(b"<feed")) if idx >= 0]
    if starts:
        start = min(starts)
        if start > 0:
            return raw[start:]
    return raw


class RssIndexer(BaseIndexer):
    """Generic RSS/Atom feed indexer supporting {query} URL templates or local keyword filtering."""

    def search(self, query: str, media_type: str = "", limit: int = 50) -> list[TorrentResult]:
        raw_url = str(self.config.get("rss_url") or self.config.get("base_url") or "").strip()
        if not raw_url:
            raise IndexerError("RSS 索引器未配置订阅地址")

        q = (query or "").strip()
        q_enc = urllib.parse.quote(q)
        has_placeholder = ("{query}" in raw_url) or ("{query_encoded}" in raw_url)
        url = raw_url.replace("{query_encoded}", q_enc).replace("{query}", q_enc)

        resp = http_request(
            url,
            headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"},
            proxy_url=self.proxy_url,
            timeout=self.timeout,
        )
        if not resp.body or not resp.body.strip():
            raise IndexerError("RSS 响应内容为空")
        head_low = resp.body[:1500].decode("utf-8", errors="ignore").lstrip().lower()
        if any(m in head_low for m in ("just a moment", "cf-browser-verification", "challenge-platform", "error code: 1015")):
            raise IndexerError("RSS 站点触发 Cloudflare 防护或限流，请稍后重试")
        try:
            parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
            root = etree.fromstring(_trim_xml_prefix(resp.body), parser=parser)
        except Exception as e:
            raise IndexerError(f"RSS XML 解析失败: {e}")
        if root is None:
            raise IndexerError("RSS 响应内容为空")

        results: list[TorrentResult] = []
        items = root.xpath(".//*[local-name()='item' or local-name()='entry']")
        tokens = [tok.lower() for tok in q.split() if tok] if (q and not has_placeholder) else []

        for node in items:
            title = _unescape_html_entities(_child_text(node, ("title",)))
            if not title:
                continue
            if tokens and not all(tok in title.lower() for tok in tokens):
                continue

            download_url = ""
            magnet_url = ""
            details_url = _child_text(node, ("link", "guid"))
            size_bytes = 0
            seeders = 0
            leechers = 0
            peers_total: int | None = None
            info_hash = ""
            pub_raw = _child_text(node, ("pubdate", "published", "updated"))

            for child in node:
                if not isinstance(child.tag, str):
                    continue
                lname = _local(child.tag)
                if lname == "enclosure":
                    href = (child.attrib.get("url") or "").strip()
                    if href.startswith("magnet:"):
                        magnet_url = href
                    elif href:
                        download_url = href
                    if child.attrib.get("length"):
                        parsed_len = parse_size_bytes(child.attrib["length"])
                        # Ignore bogus placeholder enclosure lengths (e.g. DMHY length="1")
                        if parsed_len >= 1024:
                            size_bytes = max(size_bytes, parsed_len)
                elif lname == "link":
                    href = (child.attrib.get("href") or (child.text or "")).strip()
                    rel = (child.attrib.get("rel") or "").lower()
                    ltype = (child.attrib.get("type") or "").lower()
                    if href.startswith("magnet:"):
                        magnet_url = href
                    elif "bittorrent" in ltype or href.lower().endswith(".torrent"):
                        download_url = href
                    elif rel in ("", "alternate") and not details_url:
                        details_url = href
                elif lname == "torrent":
                    # Mikan-style <torrent><contentLength>...</contentLength><pubDate>...</pubDate></torrent>
                    cl = _child_text(child, ("contentlength", "size"))
                    if cl:
                        size_bytes = max(size_bytes, parse_size_bytes(cl))
                    tp = _child_text(child, ("pubdate",))
                    if tp and not pub_raw:
                        pub_raw = tp
                elif lname == "seeders" and child.text:
                    seeders = parse_int(child.text)
                elif lname == "leechers" and child.text:
                    leechers = parse_int(child.text)
                elif lname == "size" and child.text:
                    parsed_sz = parse_size_bytes(child.text)
                    if parsed_sz >= 1024:
                        size_bytes = max(size_bytes, parsed_sz)
                elif lname == "description" and child.text and size_bytes < 1024:
                    parsed_desc_sz = parse_size_bytes(child.text)
                    if parsed_desc_sz >= 1024 * 1024:
                        size_bytes = parsed_desc_sz
                elif lname == "infohash" and child.text:
                    info_hash = child.text.strip().lower()
                elif lname == "attr":
                    aname = (child.attrib.get("name") or "").lower()
                    aval = (child.attrib.get("value") or "").strip()
                    if aname == "size":
                        size_bytes = max(size_bytes, parse_size_bytes(aval))
                    elif aname == "seeders":
                        seeders = parse_int(aval)
                    elif aname == "peers":
                        peers_total = parse_int(aval)
                    elif aname == "infohash":
                        info_hash = aval.lower()
                    elif aname == "magneturl":
                        magnet_url = aval

            if peers_total is not None:
                leechers = max(0, peers_total - seeders)

            if not download_url and details_url.lower().endswith(".torrent"):
                download_url = details_url
            if not download_url and not magnet_url:
                if details_url.startswith("magnet:"):
                    magnet_url = details_url
                elif details_url:
                    download_url = details_url

            results.append(
                TorrentResult(
                    title=title,
                    download_url=download_url,
                    magnet_url=magnet_url,
                    info_hash=info_hash,
                    details_url=details_url,
                    size_bytes=size_bytes,
                    seeders=seeders,
                    leechers=leechers,
                    published_at=parse_pub_timestamp(pub_raw),
                    indexer_id=int(self.config.get("id") or 0),
                    indexer_name=str(self.config.get("name") or ""),
                    category=media_type,
                )
            )
            if len(results) >= limit:
                break

        return results
