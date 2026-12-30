# -*- coding: utf-8 -*-
"""On-demand WebP poster cache with SSRF host allowlist, Bangumi CDN sizing, and atomic disk replacement."""
from __future__ import annotations

import hashlib
import io
import os
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

from PIL import Image, ImageOps

from app.core.http_client import http_request

# Bound decompression/body sizes even though only allowlisted poster hosts are fetched.
MAX_POSTER_PIXELS = 60_000_000
MAX_POSTER_BYTES = 15 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = MAX_POSTER_PIXELS

ALLOWED_POSTER_HOSTS = frozenset({
    "image.tmdb.org",
    "lain.bgm.tv",
    "bgm.tv",
    "chii.in",
    "media.themoviedb.org",
})

TMDB_POSTER_HOSTS = frozenset({"image.tmdb.org", "media.themoviedb.org"})
BGM_POSTER_HOSTS = frozenset({"lain.bgm.tv", "bgm.tv", "chii.in"})

_BGM_COVER_RE = re.compile(r"^https?://lain\.bgm\.tv/pic/cover/(?:l|c|m|s)/(.+)$", re.I)


def resolve_poster_proxy_url(url: str, settings: dict[str, Any]) -> str:
    """Route poster fetches per metadata source switch (TMDB vs BANGUMI) when global proxy is enabled."""
    if not settings.get("proxy_enabled"):
        return ""
    proxy_url = str(settings.get("proxy_url") or "").strip()
    if not proxy_url:
        return ""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except Exception:
        return proxy_url
    if host in TMDB_POSTER_HOSTS:
        return proxy_url if settings.get("tmdb_use_proxy", True) else ""
    if host in BGM_POSTER_HOSTS:
        return proxy_url if settings.get("bgm_use_proxy", True) else ""
    return proxy_url


class PosterThumbCache:
    def __init__(self, data_dir: str):
        self.cache_dir = os.path.join(os.path.abspath(data_dir), "thumbs")
        os.makedirs(self.cache_dir, exist_ok=True)
        self._locks_guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        # High-throughput bounded upstream pool (12 parallel fetches keeps 50-poster walls snappy without flooding proxy)
        self._fetch_sem = threading.BoundedSemaphore(12)
        self._prewarm_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="poster-warm")
        self._prewarm_guard = threading.Lock()
        self._prewarm_inflight: set[str] = set()

    def _get_lock(self, key: str) -> threading.Lock:
        with self._locks_guard:
            lk = self._key_locks.get(key)
            if lk is None:
                if len(self._key_locks) > 1024:
                    self._key_locks.clear()
                lk = threading.Lock()
                self._key_locks[key] = lk
            return lk

    @staticmethod
    def validate_url(url: str) -> bool:
        try:
            u = urlsplit(url)
            return u.scheme in ("http", "https") and (u.hostname or "").lower() in ALLOWED_POSTER_HOSTS
        except Exception:
            return False

    @classmethod
    def _validate_redirect(cls, url: str) -> None:
        if not cls.validate_url(url):
            raise ValueError("重定向目标不在允许的海报域名列表中")

    @staticmethod
    def _candidate_fetch_urls(url: str, thumb: bool) -> list[str]:
        norm = url.replace("http://lain.bgm.tv/", "https://lain.bgm.tv/")
        m = _BGM_COVER_RE.match(norm)
        if m and thumb:
            # Prefer Bangumi's pre-generated static /pic/cover/c/ (~45KB, 3.6x faster than live /r/400/ resizer)
            rel = m.group(1)
            return [
                f"https://lain.bgm.tv/pic/cover/c/{rel}",
                f"https://lain.bgm.tv/r/400/pic/cover/l/{rel}",
                norm,
            ]
        return [norm]

    def _disk_path(self, url: str, thumb: bool) -> tuple[str, str, str]:
        suffix = "w360.webp" if thumb else "orig.webp"
        digest = hashlib.sha256(f"{url}|{suffix}".encode("utf-8")).hexdigest()[:32]
        sub_dir = os.path.join(self.cache_dir, digest[:2])
        dst_path = os.path.join(sub_dir, f"{digest}_{suffix}")
        return digest, sub_dir, dst_path

    def prewarm_urls(
        self,
        urls: list[str],
        *,
        proxy_url: str = "",
        settings: dict[str, Any] | None = None,
        limit: int = 30,
    ) -> None:
        """Asynchronously warm uncached poster thumbnails in the background so grid renders feel instant."""
        queued = 0
        for raw_url in urls:
            if queued >= limit:
                break
            u = (raw_url or "").strip()
            if not u or not self.validate_url(u):
                continue
            digest, _, dst_path = self._disk_path(u, True)
            if os.path.isfile(dst_path):
                continue
            with self._prewarm_guard:
                if digest in self._prewarm_inflight or len(self._prewarm_inflight) >= 120:
                    continue
                self._prewarm_inflight.add(digest)

            job_proxy = resolve_poster_proxy_url(u, settings) if settings is not None else proxy_url

            def _job(target_url: str = u, key: str = digest, item_proxy: str = job_proxy) -> None:
                try:
                    self.get_or_fetch(target_url, thumb=True, proxy_url=item_proxy)
                except Exception:
                    pass
                finally:
                    with self._prewarm_guard:
                        self._prewarm_inflight.discard(key)

            try:
                self._prewarm_pool.submit(_job)
                queued += 1
            except Exception:
                with self._prewarm_guard:
                    self._prewarm_inflight.discard(digest)

    def get_or_fetch(self, url: str, *, thumb: bool = True, proxy_url: str = "") -> tuple[bytes, str]:
        if not self.validate_url(url):
            raise ValueError("不支持的海报来源域名")
        digest, sub_dir, dst_path = self._disk_path(url, thumb)

        if os.path.isfile(dst_path):
            with open(dst_path, "rb") as f:
                return f.read(), "image/webp"

        lk = self._get_lock(digest)
        with lk:
            if os.path.isfile(dst_path):
                with open(dst_path, "rb") as f:
                    return f.read(), "image/webp"

            last_err: Exception | None = None
            raw_body: bytes | None = None
            with self._fetch_sem:
                for cand in self._candidate_fetch_urls(url, thumb):
                    try:
                        resp = http_request(
                            cand,
                            proxy_url=proxy_url,
                            timeout=12,
                            validate_redirect=self._validate_redirect,
                            max_bytes=MAX_POSTER_BYTES,
                        )
                        if resp.body:
                            raw_body = resp.body
                            break
                    except Exception as e:
                        last_err = e
            if not raw_body:
                raise last_err or RuntimeError("海报拉取失败")

            try:
                img = Image.open(io.BytesIO(raw_body))
                if img.width * img.height > MAX_POSTER_PIXELS:
                    raise ValueError("海报图片分辨率过大")
            except ValueError:
                raise
            except Exception:
                raise ValueError("无法解析海报图片")
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            if thumb and img.width > 360:
                new_h = max(1, int(img.height * (360 / img.width)))
                img = img.resize((360, new_h), Image.Resampling.BILINEAR)
            buf = io.BytesIO()
            # method=1 is ~4-5x faster CPU than method=4 with virtually identical file size & quality
            img.save(buf, format="WEBP", quality=80, method=1)
            out_bytes = buf.getvalue()
            os.makedirs(sub_dir, exist_ok=True)
            tmp_path = f"{dst_path}.{uuid.uuid4().hex}.tmp"
            with open(tmp_path, "wb") as f:
                f.write(out_bytes)
            os.replace(tmp_path, dst_path)
            return out_bytes, "image/webp"
