# -*- coding: utf-8 -*-
"""Standard Torznab / Newznab XML API adapter."""
from __future__ import annotations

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

_MEDIA_CAT_MAP = {
    "movie": "2000",
    "tv": "5000",
    "anime": "5070",
}


class TorznabIndexer(BaseIndexer):
    """Connects to any standard Torznab endpoint (e.g. external indexer proxy or tracker API)."""

    def _endpoint(self) -> str:
        base = str(self.config.get("base_url") or "").strip().rstrip("/")
        if not base:
            raise IndexerError("TORZNAB 索引器未配置接口地址")
        return base

    def test(self) -> dict[str, object]:
        base = self._endpoint()
        params = {"t": "caps"}
        api_key = str(self.config.get("api_key") or "").strip()
        if api_key:
            params["apikey"] = api_key
        resp = http_request(
            base,
            params=params,
            headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"},
            proxy_url=self.proxy_url,
            timeout=self.timeout,
        )
        if not resp.body or not resp.body.strip():
            raise IndexerError("TORZNAB 能力探测返回空响应")
        parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
        root = etree.fromstring(resp.body, parser=parser)
        if root is None:
            raise IndexerError("TORZNAB 能力探测返回空响应")
        err = root.xpath("self::error | .//*[local-name()='error']")
        if err:
            desc = err[0].attrib.get("description") or err[0].attrib.get("code") or "未知错误"
            raise IndexerError(f"TORZNAB 接口错误: {desc}")
        return {"ok": True, "sample_count": 1, "message": "TORZNAB 能力探测通过"}

    def search(self, query: str, media_type: str = "", limit: int = 50) -> list[TorrentResult]:
        base = self._endpoint()
        params: dict[str, str] = {"t": "search", "limit": str(limit)}
        if query.strip():
            params["q"] = query.strip()
        cat = _MEDIA_CAT_MAP.get(media_type, "")
        if cat:
            params["cat"] = cat
        api_key = str(self.config.get("api_key") or "").strip()
        if api_key:
            params["apikey"] = api_key

        resp = http_request(
            base,
            params=params,
            headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"},
            proxy_url=self.proxy_url,
            timeout=self.timeout,
        )
        if not resp.body or not resp.body.strip():
            raise IndexerError("TORZNAB 返回空 XML")
        parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
        root = etree.fromstring(resp.body, parser=parser)
        if root is None:
            raise IndexerError("TORZNAB 返回空 XML")

        err = root.xpath("self::error | .//*[local-name()='error']")
        if err:
            desc = err[0].attrib.get("description") or err[0].attrib.get("code") or "认证或参数错误"
            raise IndexerError(f"TORZNAB 错误: {desc}")

        out: list[TorrentResult] = []
        for item in root.xpath(".//*[local-name()='item']"):
            title = (item.findtext("title") or "").strip()
            if not title:
                continue
            link = (item.findtext("link") or "").strip()
            guid = (item.findtext("guid") or "").strip()
            comments = (item.findtext("comments") or "").strip()
            pub_raw = (item.findtext("pubDate") or "").strip()
            size_bytes = parse_size_bytes(item.findtext("size"))
            download_url = ""
            magnet_url = ""
            seeders = 0
            leechers = 0
            peers_total: int | None = None
            info_hash = ""

            enc = item.find("enclosure")
            if enc is not None:
                u = (enc.attrib.get("url") or "").strip()
                if u.startswith("magnet:"):
                    magnet_url = u
                elif u:
                    download_url = u
                if enc.attrib.get("length"):
                    size_bytes = max(size_bytes, parse_size_bytes(enc.attrib["length"]))

            for attr in item.xpath("./*[local-name()='attr']"):
                k = (attr.attrib.get("name") or "").lower()
                v = (attr.attrib.get("value") or "").strip()
                if k == "size":
                    size_bytes = max(size_bytes, parse_size_bytes(v))
                elif k == "seeders":
                    seeders = parse_int(v)
                elif k == "peers":
                    peers_total = parse_int(v)
                elif k == "infohash":
                    info_hash = v.lower()
                elif k == "magneturl":
                    magnet_url = v

            if peers_total is not None:
                leechers = max(0, peers_total - seeders)

            if not download_url and link:
                if link.startswith("magnet:"):
                    magnet_url = link
                else:
                    download_url = link

            out.append(
                TorrentResult(
                    title=title,
                    download_url=download_url,
                    magnet_url=magnet_url,
                    info_hash=info_hash,
                    details_url=comments or guid,
                    size_bytes=size_bytes,
                    seeders=seeders,
                    leechers=leechers,
                    published_at=parse_pub_timestamp(pub_raw),
                    indexer_id=int(self.config.get("id") or 0),
                    indexer_name=str(self.config.get("name") or ""),
                    category=media_type,
                )
            )
            if len(out) >= limit:
                break
        return out
