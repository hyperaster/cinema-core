# -*- coding: utf-8 -*-
"""HTTP/1.1 router, static SPA server, and poster WebP proxy for CINEMA HUB."""
from __future__ import annotations

import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from app import APP_NAME, APP_VERSION
from app.api.auth_api import handle_auth
from app.api.indexer_api import handle_indexers
from app.api.media_api import handle_media
from app.api.sub_api import handle_subscriptions
from app.api.system_api import handle_system
from app.auth import AuthService
from app.core.http_client import HttpError
from app.core.thumb_cache import PosterThumbCache, resolve_poster_proxy_url
from app.db import DataStore
from app.indexers.base import IndexerError
from app.indexers.registry import IndexerRegistry
from app.mediaserver.emby import MediaServerClient
from app.services.discover_service import DiscoverService
from app.services.sub_service import SubscriptionService
from app.services.task_service import TaskService

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/svg+xml", ".svg")


def _reject_nonfinite_json(value: str) -> Any:
    raise ValueError(f"不支持的 JSON 常量: {value}")


class CinemaHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    block_on_close = False


class AppContext:
    def __init__(self, data_dir: str, web_dir: str):
        self.web_dir = os.path.realpath(web_dir)
        self.store = DataStore(data_dir)
        self.auth = AuthService(self.store)
        self.thumbs = PosterThumbCache(data_dir)
        self.indexers = IndexerRegistry(self.store)
        self.media_server = MediaServerClient(self.store)
        self.discover = DiscoverService(self.store, self.media_server, self.thumbs)
        self.tasks = TaskService(self.store, self.media_server)
        self.subs = SubscriptionService(self.store, self.indexers, self.tasks, self.discover, self.media_server)


def make_handler(ctx: AppContext):
    class CinemaHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _unread_body(self) -> bool:
            if self.headers.get("Transfer-Encoding"):
                return True
            raw_cl = self.headers.get("Content-Length")
            try:
                clen = int(raw_cl or "0")
            except (TypeError, ValueError):
                return True
            return clen > 0 and not getattr(self, "_body_consumed", False)

        def _send_bytes(
            self,
            status: int,
            payload: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            has_cc = bool(extra_headers and any(k.lower() == "cache-control" for k in extra_headers))
            if not has_cc:
                self.send_header("Cache-Control", "no-store" if content_type.startswith("application/json") else "public, max-age=86400")
            if self._unread_body():
                self.send_header("Connection", "close")
                self.close_connection = True
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def _send_json(self, status: int, obj: Any, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8", extra_headers)

        def _read_json_body(self) -> dict[str, Any]:
            cl = int(self.headers.get("Content-Length") or 0)
            if cl <= 0:
                self._body_consumed = True
                return {}
            if cl > 4 * 1024 * 1024:
                raise ValueError("请求体过大")
            raw = self.rfile.read(cl)
            self._body_consumed = True
            if not raw:
                return {}
            data = json.loads(raw.decode("utf-8"), parse_constant=_reject_nonfinite_json)
            if not isinstance(data, dict):
                raise ValueError("请求体必须为 JSON 对象")
            return data

        def _dispatch(self, method: str) -> None:
            self._body_consumed = False
            parsed = urlsplit(self.path)
            path = unquote(parsed.path)
            qs_multi = parse_qs(parsed.query)
            query = {k: v[0] for k, v in qs_multi.items() if v}

            # Public health endpoint (strictly no sensitive metadata)
            if method in ("GET", "HEAD") and path == "/api/health":
                self._send_json(200, {"ok": True, "app": APP_NAME, "version": APP_VERSION})
                return

            if path.startswith("/api/"):
                try:
                    body = self._read_json_body() if method in ("POST", "PUT", "PATCH") else {}
                except Exception as e:
                    self._send_json(400, {"error": f"无效的请求体: {e}"})
                    return

                user = ctx.auth.authenticate_request(self.headers, self.path)

                try:
                    if path.startswith("/api/auth/"):
                        st, obj, hdrs = handle_auth(method, path, body, user, ctx.store, ctx.auth)
                        self._send_json(st, obj, hdrs)
                        return

                    if not user:
                        self._send_json(401, {"error": "请先登录", "setup_required": not ctx.store.has_any_user()})
                        return

                    if method == "GET" and path == "/api/poster":
                        raw_url = query.get("url") or ""
                        thumb = query.get("thumb", "1") != "0"
                        settings = ctx.store.get_settings()
                        proxy_url = resolve_poster_proxy_url(raw_url, settings)
                        img_bytes, ctype = ctx.thumbs.get_or_fetch(raw_url, thumb=thumb, proxy_url=proxy_url)
                        self._send_bytes(200, img_bytes, ctype, {"Cache-Control": "public, max-age=604800"})
                        return

                    if method == "GET" and path.startswith("/api/media-server/image/"):
                        item_id = path[len("/api/media-server/image/") :]
                        try:
                            img_bytes, ctype = ctx.media_server.fetch_item_image(item_id)
                            self._send_bytes(
                                200,
                                img_bytes,
                                ctype,
                                {"Cache-Control": "private, max-age=3600"},
                            )
                        except Exception as e:
                            self._send_json(404, {"error": str(e) or "媒体库海报不存在"})
                        return

                    if path.startswith("/api/indexers"):
                        st, obj = handle_indexers(method, path, body, ctx.store, ctx.indexers)
                        self._send_json(st, obj)
                        return

                    if path.startswith("/api/subscriptions"):
                        st, obj = handle_subscriptions(method, path, query, body, ctx.store, ctx.subs)
                        self._send_json(st, obj)
                        return

                    if path.startswith("/api/media/") or path.startswith("/api/tasks") or path.startswith("/api/downloads"):
                        st, obj = handle_media(
                            method,
                            path,
                            query,
                            body,
                            ctx.store,
                            ctx.discover,
                            ctx.tasks,
                            ctx.media_server,
                        )
                        self._send_json(st, obj)
                        return

                    if path.startswith("/api/settings") or path.startswith("/api/system/"):
                        st, obj = handle_system(
                            method,
                            path,
                            body,
                            ctx.store,
                            ctx.discover,
                            ctx.tasks,
                            ctx.media_server,
                            is_admin=bool(user.get("is_admin")),
                        )
                        self._send_json(st, obj)
                        return

                    self._send_json(404, {"error": "接口不存在"})
                except (ValueError, IndexerError) as e:
                    self._send_json(400, {"error": str(e)})
                except HttpError as e:
                    if e.status == 0 or 400 <= e.status < 500:
                        self._send_json(400 if e.status == 0 else e.status, {"error": str(e)})
                    else:
                        self._send_json(502, {"error": str(e)})
                except FileNotFoundError as e:
                    self._send_json(404, {"error": str(e)})
                except (TypeError, OverflowError) as e:
                    self._send_json(400, {"error": str(e)})
                except Exception as e:
                    self._send_json(500, {"error": str(e)})
                return

            # Static SPA serving with os.path.commonpath prefix traversal guard
            if method not in ("GET", "HEAD"):
                self._send_json(405, {"error": "方法不允许"})
                return
            self._serve_static(path)

        def _serve_static(self, req_path: str) -> None:
            rel = req_path.lstrip("/") or "index.html"
            candidate = os.path.realpath(os.path.join(ctx.web_dir, rel))
            try:
                if os.path.commonpath([ctx.web_dir, candidate]) != ctx.web_dir:
                    self._send_json(403, {"error": "禁止访问"})
                    return
            except ValueError:
                self._send_json(403, {"error": "禁止访问"})
                return

            if os.path.isdir(candidate):
                candidate = os.path.join(candidate, "index.html")
            if not os.path.isfile(candidate):
                # SPA fallback for client routes (only if not requesting an explicit missing asset extension)
                if "." in os.path.basename(rel) and not rel.endswith(".html"):
                    self._send_json(404, {"error": "静态资源不存在"})
                    return
                candidate = os.path.join(ctx.web_dir, "index.html")
                if not os.path.isfile(candidate):
                    self._send_bytes(200, b"CINEMA HUB backend is running; build frontend first.", "text/plain; charset=utf-8")
                    return

            ctype = mimetypes.guess_type(candidate)[0] or "application/octet-stream"
            with open(candidate, "rb") as f:
                raw = f.read()
            is_hashed_asset = rel.startswith("assets/")
            cache = "public, max-age=31536000, immutable" if is_hashed_asset else "no-cache, must-revalidate"
            self._send_bytes(200, raw, ctype, {"Cache-Control": cache})

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_HEAD(self) -> None:
            self._dispatch("HEAD")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

    return CinemaHandler
