# -*- coding: utf-8 -*-
"""Lightweight background scheduler with re-entrancy locks and graceful stop."""
from __future__ import annotations

import threading
from typing import Callable


class BackgroundScheduler:
    def __init__(self, get_interval_fn: Callable[[], int], tick_fn: Callable[[], None]):
        self._get_interval = get_interval_fn
        self._tick = tick_fn
        self._stop_event = threading.Event()
        self._run_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            if not self._stop_event.is_set():
                return
            # A previous stop() was requested while a tick was still finishing; wait briefly.
            self._thread.join(timeout=5.0)
            if self._thread.is_alive():
                return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="cinema-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def trigger_now(self) -> None:
        if not self._run_lock.acquire(blocking=False):
            return
        try:
            self._tick()
        finally:
            self._run_lock.release()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                interval = max(10, int(self._get_interval() or 30))
            except Exception:
                interval = 30
            if self._stop_event.wait(timeout=interval):
                break
            try:
                self.trigger_now()
            except Exception:
                pass
