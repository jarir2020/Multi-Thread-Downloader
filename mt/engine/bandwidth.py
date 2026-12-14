"""Global bandwidth cap shared by *all* downloads in this process.

A single Pacer instance is consulted by every worker after each chunk, on
top of the per-download pacer, so total throughput across simultaneous
downloads never exceeds the cap. The cap is configurable and persisted to
the user data dir so it survives restarts.
"""

import json
import os
import threading

from .pacer import Pacer

_DATA_ENV = "MTD_DATA_DIR"
SETTINGS = "settings.json"

_lock = threading.Lock()
_limiter = Pacer(0)          # 0 = unlimited


def _settings_path():
    d = os.environ.get(_DATA_ENV) or \
        os.path.join(os.path.expanduser("~"), ".local", "share", "mtd")
    return os.path.join(d, SETTINGS)


def load_persisted():
    """Global limit (KB/s) saved on disk, 0 if none/corrupt."""
    try:
        with open(_settings_path()) as f:
            return int(json.load(f).get("global_limit_kbps", 0))
    except (OSError, json.JSONDecodeError, ValueError):
        return 0


def get_global_limit_kbps():
    return int(_limiter.limit) // 1024


def set_global_limit_kbps(kbps, persist=True):
    """Set the process-wide cap (0 = unlimited); persist to disk by default."""
    global _limiter
    kbps = int(kbps or 0)
    with _lock:
        _limiter = Pacer(kbps * 1024)
        if persist:
            try:
                path = _settings_path()
                os.makedirs(os.path.dirname(path), exist_ok=True)
                try:
                    with open(path) as f:
                        data = json.load(f)
                except (OSError, json.JSONDecodeError):
                    data = {}
                data["global_limit_kbps"] = kbps
                with open(path, "w") as f:
                    json.dump(data, f)
            except OSError:
                pass
    return kbps


def throttle(n):
    """Seconds the global limiter wants us to wait after sending n bytes."""
    return _limiter.compute_wait(n)
