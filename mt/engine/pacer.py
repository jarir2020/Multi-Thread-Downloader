"""Per-task throughput pacer: a smooth cap shared by all worker threads."""

import threading
import time


class Pacer:
    """Enforces an average byte-rate cap for one download.

    Workers call ``account(n)`` after writing n bytes; if they are running
    ahead of the cap, account() sleeps (in small slices so pause/cancel stay
    responsive) until the allotted time for those bytes has elapsed.
    """

    STALE_WINDOW = 2.0   # idle longer than this (probe, pause) -> forget backlog

    def __init__(self, limit_bps=0):
        self.limit = int(limit_bps or 0)
        self._lock = threading.Lock()
        self._w_start = time.time()
        self._w_bytes = 0

    def account(self, n, task=None):
        """Record n written bytes and throttle if ahead of the cap."""
        if not self.limit:
            return
        with self._lock:
            now = time.time()
            if now - self._w_start > self.STALE_WINDOW:
                self._w_start = now          # long idle: don't pay for it
                self._w_bytes = 0
            self._w_bytes += n
            need = self._w_bytes / self.limit - (now - self._w_start)
            if need <= 0:
                return
            self._w_start = now + need        # resync the pacing window
            self._w_bytes = 0
        deadline = time.time() + need
        while time.time() < deadline:
            if task is not None and (task._stop.is_set() or task._paused.is_set()):
                return                        # let pause/cancel win over sleep
            time.sleep(min(0.1, max(0.0, deadline - time.time())))
