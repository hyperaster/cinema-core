# -*- coding: utf-8 -*-
"""Unified HTTP client with Keep-Alive connection pooling, explicit proxy routing, and safe timeouts."""
from __future__ import annotations

import gzip
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from typing import Any, Optional

try:
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
except ImportError:
    urllib3 = None  # type: ignore[assignment]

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


_POOL_LOCK = threading.Lock()
_POOLS: dict[str, Any] = {}


def _get_urllib3_pool(proxy_url: str = "") -> Any:
    key = (proxy_url or "").strip()
    with _POOL_LOCK:
        pool = _POOLS.get(key)
        if pool is None:
            # Allow up to 5 HTTP redirects (301/302/307/308) while keeping connect/read/status retries at 0
            redirect_retry = urllib3.Retry(total=5, connect=0, read=0, status=0, other=0, redirect=5)
            if key:
                pool = urllib3.ProxyManager(
                    key,
                    num_pools=12,
                    maxsize=16,
                    retries=redirect_retry,
                )
            else:
                pool = urllib3.PoolManager(
                    num_pools=12,
                    maxsize=16,
                    retries=redirect_retry,
                )
            # Keep pool cache bounded if user rotates proxies frequently
            if len(_POOLS) >= 8:
                _POOLS.clear()
            _POOLS[key] = pool
        return pool


def build_opener(proxy_url: str = "") -> urllib.request.OpenerDirector:
    if proxy_url:
        handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    else:
        handler = urllib.request.ProxyHandler({})
    return urllib.request.build_opener(handler)


def _decode_body(raw: bytes, headers: dict[str, str]) -> bytes:
    if not raw:
        return raw
    enc = headers.get("content-encoding", "").lower()
    if enc == "gzip" or (not enc and raw[:2] == b"\x1f\x8b"):
        try:
            return gzip.decompress(raw)
        except Exception:
            return raw
    if enc == "deflate":
        try:
            return zlib.decompress(raw)
        except zlib.error:
            try:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
            except Exception:
                return raw
    return raw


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
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate",
    }
    if headers:
        req_headers.update(headers)

    body_bytes = data
    if json_body is not None:
        body_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")

    m = method.upper()
    read_timeout = max(4.0, float(timeout or 18))
    connect_timeout = min(8.0, read_timeout)

    if urllib3 is not None:
        pool = _get_urllib3_pool(proxy_url)
        last_err: Exception | None = None
        # Retry only on connection failures or transient 502/503/504; never double-wait on slow read timeouts
        max_attempts = 2
        for attempt in range(max_attempts):
            try:
                use_headers = dict(req_headers)
                if attempt > 0:
                    use_headers["Connection"] = "close"
                resp = pool.request(
                    m,
                    url,
                    body=body_bytes,
                    headers=use_headers,
                    timeout=urllib3.Timeout(connect=connect_timeout, read=read_timeout),
                    redirect=True,
                    decode_content=False,
                )
                status = int(resp.status)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                raw = _decode_body(resp.data, resp_headers)
                if status == 429:
                    raise HttpError("HTTP 429 触发站点频率限制，请稍后重试", status=429)
                if 300 <= status < 400:
                    loc = resp_headers.get("location", "")
                    raise HttpError(f"HTTP {status} 重定向未完成" + (f" ({loc[:100]})" if loc else ""), status=status)
                if status >= 400:
                    snippet = raw[:300].decode("utf-8", errors="replace").strip()
                    if status in (502, 503, 504) and attempt + 1 < max_attempts:
                        last_err = HttpError(f"HTTP {status}", status=status)
                        continue
                    raise HttpError(
                        f"HTTP {status}" + (f" ({snippet[:120]})" if snippet else ""),
                        status=status,
                    )
                final_url = resp.geturl() if hasattr(resp, "geturl") and resp.geturl() else url
                return HttpResponse(status=status, headers=resp_headers, body=raw, url=final_url)
            except HttpError:
                raise
            except urllib3.exceptions.ReadTimeoutError:
                raise HttpError(f"请求超时 ({int(read_timeout)}s)")
            except (urllib3.exceptions.ConnectTimeoutError, urllib3.exceptions.ProtocolError, urllib3.exceptions.NewConnectionError) as e:
                last_err = HttpError(f"网络连接失败: {e}")
                if attempt + 1 < max_attempts:
                    continue
                raise last_err
            except Exception as e:
                last_err = HttpError(f"请求异常: {e}")
                if attempt + 1 < max_attempts:
                    continue
                raise last_err
        raise last_err or HttpError("请求失败")

    # Fallback to stdlib urllib when urllib3 is unavailable
    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method=m)
    opener = build_opener(proxy_url)
    try:
        with opener.open(req, timeout=read_timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            raw = _decode_body(resp.read(), resp_headers)
            return HttpResponse(
                status=int(getattr(resp, "status", 200)),
                headers=resp_headers,
                body=raw,
                url=resp.geturl(),
            )
    except urllib.error.HTTPError as e:
        err_headers = {k.lower(): v for k, v in e.headers.items()} if e.headers else {}
        err_body = b""
        try:
            err_body = _decode_body(e.read(), err_headers)[:300]
        except Exception:
            pass
        if int(e.code) == 429:
            raise HttpError("HTTP 429 触发站点频率限制，请稍后重试", status=429)
        snippet = err_body.decode("utf-8", errors="replace").strip()
        raise HttpError(f"HTTP {e.code}: {e.reason}" + (f" ({snippet[:120]})" if snippet else ""), status=int(e.code))
    except urllib.error.URLError as e:
        raise HttpError(f"网络请求失败: {e.reason}")
    except TimeoutError:
        raise HttpError(f"请求超时 ({int(read_timeout)}s)")
    except Exception as e:
        raise HttpError(f"请求异常: {e}")
