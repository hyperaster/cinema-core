# -*- coding: utf-8 -*-
"""On-demand WebP poster cache with SSRF host allowlist and atomic disk replacement."""
from __future__ import annotations

import hashlib
import io
import os
import threading
from urllib.parse import urlsplit

from PIL import Image, ImageOps

from app.core.http_client import http_request

ALLOWED_POSTER_HOSTS = frozenset({
    "image.tmdb.org",
    "lain.bgm.tv",
    "bgm.tv",
    "chii.in",
    "media.themoviedb.org",
})


class PosterThumbCache:
    def __init__(self, data_dir: str):
        self.cache_dir = os.path.join(os.path.abspath(data_dir), "thumbs")
        os.makedirs(self.cache_dir, exist_ok=True)
        self._locks_guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}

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
            resp = http_request(url, proxy_url=proxy_url, timeout=15)
            img = Image.open(io.BytesIO(resp.body))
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
