# -*- coding: utf-8 -*-
"""On-demand WebP poster cache with SSRF host allowlist, Bangumi CDN sizing, and atomic disk replacement."""
from __future__ import annotations

import hashlib
import io
import os
import re
import threading
from urllib.parse import urlsplit

from PIL import Image, ImageOps

from app.core.http_client import http_request

# Some official anime posters exceed Pillow's default 89MP decompression limit
Image.MAX_IMAGE_PIXELS = None

ALLOWED_POSTER_HOSTS = frozenset({
    "image.tmdb.org",
    "lain.bgm.tv",
    "bgm.tv",
    "chii.in",
    "media.themoviedb.org",
})

_BGM_COVER_RE = re.compile(r"^https?://lain\.bgm\.tv/pic/cover/(?:l|c|m|s)/(.+)$", re.I)


class PosterThumbCache:
    def __init__(self, data_dir: str):
        self.cache_dir = os.path.join(os.path.abspath(data_dir), "thumbs")
        os.makedirs(self.cache_dir, exist_ok=True)
        self._locks_guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        # Limit concurrent upstream poster downloads so they never saturate proxy / starve discover APIs
        self._fetch_sem = threading.BoundedSemaphore(4)

    def _get_lock(self, key: str) -> threading.Lock:
        with self._locks_guard:
            lk = self._key_locks.get(key)
            if lk is None:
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

    @staticmethod
    def _candidate_fetch_urls(url: str, thumb: bool) -> list[str]:
        norm = url.replace("http://lain.bgm.tv/", "https://lain.bgm.tv/")
        m = _BGM_COVER_RE.match(norm)
        if m and thumb:
            # Prefer Bangumi's official 400px-wide CDN resize to avoid 10-20MB cover timeouts
            return [f"https://lain.bgm.tv/r/400/pic/cover/l/{m.group(1)}", norm]
        return [norm]

    def get_or_fetch(self, url: str, *, thumb: bool = True, proxy_url: str = "") -> tuple[bytes, str]:
        if not self.validate_url(url):
            raise ValueError("不支持的海报来源域名")
        suffix = "w360.webp" if thumb else "orig.webp"
        digest = hashlib.sha256(f"{url}|{suffix}".encode("utf-8")).hexdigest()[:32]
        sub_dir = os.path.join(self.cache_dir, digest[:2])
        dst_path = os.path.join(sub_dir, f"{digest}_{suffix}")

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
                        resp = http_request(cand, proxy_url=proxy_url, timeout=14)
                        if resp.body:
                            raw_body = resp.body
                            break
                    except Exception as e:
                        last_err = e
            if not raw_body:
                raise last_err or RuntimeError("海报拉取失败")

            img = Image.open(io.BytesIO(raw_body))
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            if thumb and img.width > 360:
                new_h = max(1, int(img.height * (360 / img.width)))
                img = img.resize((360, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="WEBP", quality=82, method=4)
            out_bytes = buf.getvalue()
            os.makedirs(sub_dir, exist_ok=True)
            tmp_path = f"{dst_path}.{os.getpid()}.tmp"
            with open(tmp_path, "wb") as f:
                f.write(out_bytes)
            os.replace(tmp_path, dst_path)
            return out_bytes, "image/webp"
