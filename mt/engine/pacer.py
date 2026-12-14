"""Throughput pacer: a smooth leaky-bucket cap.

Used per download (Task.pacer) and, shared across every download, as the
global bandwidth limiter (bandwidth.py). ``compute_wait`` records how many
bytes went out and returns how long to sleep to hold the average rate; the
worker then sleeps cooperatively (in small slices) so pause/cancel stay
responsive.
"""

import threading
import time


class Pacer:
    STALE_WINDOW = 2.0   # idle longer than this (probe, pause) -> forget backlog

    def __init__(self, limit_bps=0):
        self.limit = int(limit_bps or 0)
        self._lock = threading.Lock()
        self._w_start = time.time()
        self._w_bytes = 0

    def compute_wait(self, n):
        """Record n bytes sent; return the seconds to sleep to honour the cap.

        0.0 when the cap is not set or we are within it. Thread-safe: a single
        instance may be shared by many worker threads (the global limiter)."""
        if not self.limit:
            return 0.0
        with self._lock:
            now = time.time()
            if now - self._w_start > self.STALE_WINDOW:
                self._w_start = now           # long idle: don't pay for it
                self._w_bytes = 0
            self._w_bytes += n
            need = self._w_bytes / self.limit - (now - self._w_start)
            if need <= 0:
                return 0.0
            self._w_start = now + need         # resync the pacing window
            self._w_bytes = 0
            return need

    @staticmethod
    def cooperative_sleep(seconds, task=None):
        """Sleep in <=0.1 s slices so pause/cancel are never blocked by it."""
        deadline = time.time() + max(0.0, seconds)
        while time.time() < deadline:
            if task is not None and (task._stop.is_set() or task._paused.is_set()):
                return
            time.sleep(min(0.1, max(0.0, deadline - time.time())))

    def account(self, n, task=None):
        """Record n bytes and sleep the required time (convenience wrapper)."""
        w = self.compute_wait(n)
        if w > 0:
            self.cooperative_sleep(w, task)
