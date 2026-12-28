# -*- coding: utf-8 -*-
"""Indexer data model, size/date parsers, and abstract adapter interface."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from email.utils import parsedate_to_datetime
from typing import Any

_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(TB|TiB|GB|GiB|MB|MiB|KB|KiB|B)\b", re.I)
_SIZE_MULT = {
    "b": 1,
    "kb": 1000,
    "kib": 1024,
    "mb": 1000 ** 2,
    "mib": 1024 ** 2,
    "gb": 1000 ** 3,
    "gib": 1024 ** 3,
    "tb": 1000 ** 4,
    "tib": 1024 ** 4,
}


def parse_size_bytes(raw: Any) -> int:
    if raw is None or raw == "":
        return 0
    if isinstance(raw, (int, float)):
        return max(0, int(raw))
    s = str(raw).strip().replace(",", "")
    if s.isdigit():
        return int(s)
    m = _SIZE_RE.search(s)
    if not m:
        return 0
    num = float(m.group(1))
    unit = m.group(2).lower()
    return int(num * _SIZE_MULT.get(unit, 1))


def parse_pub_timestamp(raw: str) -> int:
    s = (raw or "").strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    try:
        dt = parsedate_to_datetime(s)
        return int(dt.timestamp())
    except Exception:
        pass
    # ISO-8601 basic fallback
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return int(dt.timestamp())
    except Exception:
        return 0


def parse_int(raw: Any, default: int = 0) -> int:
    if raw is None:
        return default
    if isinstance(raw, (int, float)):
        return int(raw)
    m = re.search(r"-?\d+", str(raw).replace(",", ""))
    return int(m.group(0)) if m else default


@dataclass
class TorrentResult:
    title: str
    download_url: str = ""
    magnet_url: str = ""
    info_hash: str = ""
    details_url: str = ""
    size_bytes: int = 0
    seeders: int = 0
    leechers: int = 0
    published_at: int = 0
    indexer_id: int = 0
    indexer_name: str = ""
    category: str = ""
    subgroup: str = ""
    resolution: str = ""
    codec: str = ""
    is_pack: bool = False
    season: int | None = None
    episode: int | None = None
    episode_offset: int = 0
    is_ova: bool = False
    score: int = 0
    live_verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["live_verified"] = bool(self.live_verified)
        return out


class IndexerError(RuntimeError):
    pass


class BaseIndexer(ABC):
    def __init__(self, config: dict[str, Any], proxy_url: str = ""):
        self.config = config
        self.proxy_url = proxy_url if config.get("use_proxy") else ""
        self.timeout = int(config.get("timeout_sec") or 20)

    @abstractmethod
    def search(self, query: str, media_type: str = "", limit: int = 50) -> list[TorrentResult]:
        raise NotImplementedError

    def _prefers_query_probe(self) -> bool:
        """Return True when the indexer expects a search query (e.g. {query} template), avoiding HTTP 400 / rate-limit burn."""
        atype = str(self.config.get("adapter_type") or "").lower()
        if atype == "yaml":
            yml = str(self.config.get("yaml_content") or "")
            return "{query}" in yml or "{query_encoded}" in yml
        if atype == "rss":
            rss = str(self.config.get("rss_url") or "")
            return "{query}" in rss or "{query_encoded}" in rss
        return atype == "torznab"

    def test(self) -> dict[str, Any]:
        cats = self.config.get("categories") or []
        probe_q = "frieren" if ("anime" in cats and "movie" not in cats and "tv" not in cats) else "matrix"
        probe_order = [probe_q, ""] if self._prefers_query_probe() else ["", probe_q]
        items: list[TorrentResult] = []
        last_err: Exception | None = None
        for idx, q in enumerate(probe_order):
            try:
                items = self.search(q, media_type="", limit=10)
                if items:
                    return {"ok": True, "sample_count": len(items), "message": f"连通正常，返回 {len(items)} 条样本"}
                last_err = None
            except Exception as e:
                last_err = e
                # If the primary non-empty query failed with rate-limit or transport error, don't double-hit with empty query
                err_s = str(e)
                if idx == 0 and q and any(
                    k in err_s for k in ("429", "超时", "Connection reset", "Connection refused", "Max retries")
                ):
                    raise
        if last_err is not None:
            raise last_err
        return {"ok": True, "sample_count": len(items), "message": f"连通正常，返回 {len(items)} 条样本"}
