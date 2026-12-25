# -*- coding: utf-8 -*-
"""Entrypoint for CINEMA HUB HTTP server and background task scheduler with graceful SIGTERM shutdown."""
from __future__ import annotations

import os
import signal
import sys
import threading

# Ensure repo root is importable when invoked as `python3 app/main.py`
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from app import APP_NAME, APP_VERSION
from app.api.router import AppContext, CinemaHTTPServer, make_handler
from app.config import DATA_DIR, HOST, PORT, WEB_DIR
from app.core.scheduler import BackgroundScheduler


def main() -> None:
    ctx = AppContext(data_dir=DATA_DIR, web_dir=WEB_DIR)
    last_lib_sync = [0.0]

    def _scheduler_tick() -> None:
        import time

        try:
            ctx.tasks.sync_and_organize_active_tasks()
        except Exception:
            pass
        try:
            ctx.tasks.probe_downloader_health(min_interval_sec=120)
        except Exception:
            pass
        try:
            ctx.subs.poll_all_active(force=False)
        except Exception:
            pass
        # Auto-sync Emby / Jellyfin library progress every 20 minutes so external imports update progress automatically
        now_m = time.monotonic()
        if ctx.media_server.is_configured() and (last_lib_sync[0] == 0.0 or (now_m - last_lib_sync[0]) >= 1200.0):
            last_lib_sync[0] = now_m
            try:
                ctx.subs.sync_library_progress()
            except Exception:
                pass

    scheduler = BackgroundScheduler(
        get_interval_fn=lambda: int(ctx.store.get_settings().get("qb_poll_interval_sec") or 30),
        tick_fn=_scheduler_tick,
    )
    scheduler.start()

    # Background cache pre-warmer so initial page loads across Movie/TV/Anime (Bangumi) feel instantaneous
    def _prewarm_caches() -> None:
        import time
        time.sleep(2.0)
        for fn in (
            lambda: ctx.tasks.probe_downloader_health(min_interval_sec=0),
            lambda: ctx.discover.discover("anime", {"chart": "discover", "page": "1"}),
            lambda: ctx.discover.discover("anime", {"chart": "ranking", "period": "all", "page": "1"}),
            lambda: ctx.discover.get_anime_calendar(),
            lambda: ctx.discover.discover("movie", {"chart": "discover", "page": "1"}),
            lambda: ctx.discover.discover("tv", {"chart": "discover", "page": "1"}),
        ):
            try:
                fn()
            except Exception:
                pass

    threading.Thread(target=_prewarm_caches, name="cinema-prewarm", daemon=True).start()

    httpd = CinemaHTTPServer((HOST, PORT), make_handler(ctx))

    def _shutdown(signum: int, _frame: object) -> None:
        print(f"[{APP_NAME}] Received signal {signum}, shutting down gracefully...", flush=True)
        scheduler.stop()
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    print(f"[{APP_NAME} V{APP_VERSION}] Listening on http://{HOST}:{PORT} (data={DATA_DIR})", flush=True)
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        scheduler.stop()
        httpd.server_close()
        print(f"[{APP_NAME}] Stopped cleanly.", flush=True)


if __name__ == "__main__":
    main()
