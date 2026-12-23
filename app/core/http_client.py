# -*- coding: utf-8 -*-
"""Unified HTTP client with explicit proxy routing, gzip decoding, and safe timeouts."""
from __future__ import annotations

import gzip
import json
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from typing import Any, Optional

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class HttpError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


@dataclass
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes
    url: str

    def text(self, encoding: str = "") -> str:
        if encoding:
            return self.body.decode(encoding, errors="replace")
        ct = self.headers.get("content-type", "")
        if "charset=" in ct.lower():
            enc = ct.lower().split("charset=", 1)[1].split(";", 1)[0].strip()
            try:
                return self.body.decode(enc, errors="replace")
            except LookupError:
                pass
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text("utf-8"))


def build_opener(proxy_url: str = "") -> urllib.request.OpenerDirector:
    if proxy_url:
        handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    else:
        # Bypass environment proxy when explicitly disabled so routing is deterministic
        handler = urllib.request.ProxyHandler({})
    return urllib.request.build_opener(handler)


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[dict[str, str]] = None,
    params: Optional[dict[str, Any]] = None,
    data: Optional[bytes] = None,
    json_body: Any = None,
    proxy_url: str = "",
    timeout: int = 20,
) -> HttpResponse:
    if params:
        q = urllib.parse.urlencode(
            [(k, v) for k, v in params.items() if v is not None and v != ""],
            doseq=True,
        )
        if q:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{q}"

    req_headers: dict[str, str] = {
        "User-Agent": DEFAULT_UA,
        "Accept-Encoding": "gzip, deflate",
    }
    if headers:
        req_headers.update(headers)

    body_bytes = data
    if json_body is not None:
        body_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")

    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method=method.upper())
    max_attempts = 2 if method.upper() in ("GET", "HEAD") else 2
    per_try_timeout = min(int(timeout or 15), 14) if max_attempts > 1 else int(timeout or 15)

    last_err: Exception | None = None
    for attempt in range(max_attempts):
        opener = build_opener(proxy_url)
        try:
            with opener.open(req, timeout=per_try_timeout) as resp:
                raw = resp.read()
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                enc = resp_headers.get("content-encoding", "").lower()
                if enc == "gzip":
                    raw = gzip.decompress(raw)
                elif enc == "deflate":
                    try:
                        raw = zlib.decompress(raw)
                    except zlib.error:
                        raw = zlib.decompress(raw, -zlib.MAX_WBITS)
                return HttpResponse(
                    status=int(getattr(resp, "status", 200)),
                    headers=resp_headers,
                    body=raw,
                    url=resp.geturl(),
                )
        except urllib.error.HTTPError as e:
            err_body = b""
            try:
                err_body = e.read()[:300]
            except Exception:
                pass
            snippet = err_body.decode("utf-8", errors="replace").strip()
            # Retry once on transient gateway/5xx errors
            if e.code in (502, 503, 504) and attempt + 1 < max_attempts:
                last_err = HttpError(f"HTTP {e.code}: {e.reason}", status=int(e.code))
                continue
            raise HttpError(f"HTTP {e.code}: {e.reason}" + (f" ({snippet[:120]})" if snippet else ""), status=int(e.code))
        except urllib.error.URLError as e:
            last_err = HttpError(f"网络请求失败: {e.reason}")
            if attempt + 1 < max_attempts:
                continue
            raise last_err
        except TimeoutError:
            last_err = HttpError(f"请求超时 ({per_try_timeout}s)")
            if attempt + 1 < max_attempts:
                continue
            raise last_err
        except Exception as e:
            last_err = HttpError(f"请求异常: {e}")
            if attempt + 1 < max_attempts:
                continue
            raise last_err
    raise last_err or HttpError("请求失败")
