# -*- coding: utf-8 -*-
"""Unified HTTP client with Keep-Alive connection pooling, explicit proxy routing, and safe timeouts."""
from __future__ import annotations

import gzip
import json
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from typing import Any, Callable, Optional

try:
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
except ImportError:
    urllib3 = None  # type: ignore[assignment]

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_SOCKS_PROXY_SCHEMES = frozenset({"socks5", "socks5h", "socks4", "socks4a"})


def _build_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if hasattr(ssl, "OP_IGNORE_UNEXPECTED_EOF"):
        ctx.options |= ssl.OP_IGNORE_UNEXPECTED_EOF
    return ctx


_SSL_CONTEXT = _build_ssl_context()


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
            pool_kwargs: dict[str, Any] = {
                "num_pools": 12,
                "maxsize": 16,
                "retries": redirect_retry,
                "ssl_context": _SSL_CONTEXT,
            }
            if key:
                scheme = urllib.parse.urlsplit(key).scheme.lower()
                if scheme in _SOCKS_PROXY_SCHEMES:
                    try:
                        from urllib3.contrib.socks import SOCKSProxyManager
                    except ImportError as exc:
                        raise HttpError("使用 SOCKS 代理需要安装 pysocks 依赖", status=0) from exc
                    pool = SOCKSProxyManager(key, **pool_kwargs)
                else:
                    pool = urllib3.ProxyManager(key, **pool_kwargs)
            else:
                pool = urllib3.PoolManager(**pool_kwargs)
            # Keep pool cache bounded if user rotates proxies frequently
            if len(_POOLS) >= 8:
                _POOLS.clear()
            _POOLS[key] = pool
        return pool


class _ValidatingRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, validate: Callable[[str], None]):
        super().__init__()
        self._validate = validate

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        try:
            self._validate(target)
        except Exception as ve:
            raise urllib.error.URLError(f"禁止重定向到不安全的地址: {ve}")
        return super().redirect_request(req, fp, code, msg, headers, target)


def build_opener(
    proxy_url: str = "",
    validate_redirect: Optional[Callable[[str], None]] = None,
) -> urllib.request.OpenerDirector:
    if proxy_url:
        handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    else:
        handler = urllib.request.ProxyHandler({})
    ssl_handler = urllib.request.HTTPSHandler(context=_SSL_CONTEXT)
    if validate_redirect is not None:
        return urllib.request.build_opener(handler, ssl_handler, _ValidatingRedirectHandler(validate_redirect))
    return urllib.request.build_opener(handler, ssl_handler)


def _inflate_limited(raw: bytes, wbits: int, max_bytes: Optional[int]) -> bytes:
    if max_bytes is None:
        return zlib.decompress(raw, wbits)
    d = zlib.decompressobj(wbits)
    out = d.decompress(raw, max_bytes + 1)
    if len(out) > max_bytes or d.unconsumed_tail:
        raise HttpError("响应体过大")
    out += d.flush()
    if len(out) > max_bytes:
        raise HttpError("响应体过大")
    return out


def _decode_body(raw: bytes, headers: dict[str, str], max_bytes: Optional[int] = None) -> bytes:
    if not raw:
        return raw
    if max_bytes is not None and len(raw) > max_bytes:
        raise HttpError("响应体过大")
    enc = headers.get("content-encoding", "").lower()
    if enc == "gzip" or (not enc and raw[:2] == b"\x1f\x8b"):
        try:
            if max_bytes is None:
                return gzip.decompress(raw)
            return _inflate_limited(raw, 16 + zlib.MAX_WBITS, max_bytes)
        except HttpError:
            raise
        except Exception:
            return raw
    if enc == "deflate":
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                return _inflate_limited(raw, wbits, max_bytes)
            except HttpError:
                raise
            except Exception:
                continue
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
    validate_redirect: Optional[Callable[[str], None]] = None,
    max_bytes: Optional[int] = None,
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
                current_url = url
                current_method = m
                current_body = body_bytes
                redirects_left = 5
                while True:
                    resp = pool.request(
                        current_method,
                        current_url,
                        body=current_body,
                        headers=use_headers,
                        timeout=urllib3.Timeout(connect=connect_timeout, read=read_timeout),
                        redirect=validate_redirect is None,
                        decode_content=False,
                        preload_content=max_bytes is None,
                    )
                    status = int(resp.status)
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    if validate_redirect is not None and 300 <= status < 400:
                        loc = resp_headers.get("location", "")
                        if max_bytes is not None:
                            resp.release_conn()
                        if not loc:
                            raise HttpError(f"HTTP {status} 重定向缺少 Location", status=status)
                        if redirects_left <= 0:
                            raise HttpError("重定向次数过多", status=status)
                        next_url = urllib.parse.urljoin(current_url, loc)
                        try:
                            validate_redirect(next_url)
                        except Exception as ve:
                            raise HttpError(f"禁止重定向到不安全的地址: {ve}", status=0)
                        redirects_left -= 1
                        if status in (301, 302, 303) and current_method not in ("GET", "HEAD"):
                            current_method = "GET"
                            current_body = None
                            use_headers.pop("Content-Type", None)
                            use_headers.pop("Content-Length", None)
                        current_url = next_url
                        continue
                    if max_bytes is None:
                        raw = resp.data
                    else:
                        try:
                            raw = resp.read(max_bytes + 1)
                        finally:
                            resp.release_conn()
                    break
                raw = _decode_body(raw, resp_headers, max_bytes=max_bytes)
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
                final_url = resp.geturl() if hasattr(resp, "geturl") and resp.geturl() else current_url
                return HttpResponse(status=status, headers=resp_headers, body=raw, url=final_url)
            except HttpError:
                raise
            except ValueError:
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
    opener = build_opener(proxy_url, validate_redirect=validate_redirect)
    try:
        with opener.open(req, timeout=read_timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            raw = resp.read(max_bytes + 1) if max_bytes is not None else resp.read()
            raw = _decode_body(raw, resp_headers, max_bytes=max_bytes)
            return HttpResponse(
                status=int(getattr(resp, "status", 200)),
                headers=resp_headers,
                body=raw,
                url=resp.geturl(),
            )
    except HttpError:
        raise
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
