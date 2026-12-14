"""Persisted user settings in a single JSON file under the data dir.

Shares the file with bandwidth.py (global_limit_kbps). Keys:
    global_limit_kbps   int   (0 = unlimited)
    auto_category       bool  (sort new downloads into category folders)
    category_dirs       dict  category -> override path
    bridge_enabled      bool
    bridge_port         int
"""

import json
import os

_DATA_ENV = "MTD_DATA_DIR"
FILE = "settings.json"


def data_dir():
    d = os.environ.get(_DATA_ENV) or \
        os.path.join(os.path.expanduser("~"), ".local", "share", "mtd")
    os.makedirs(d, exist_ok=True)
    return d


def path():
    return os.path.join(data_dir(), FILE)


def load():
    try:
        with open(path()) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save(d):
    with open(path(), "w") as f:
        json.dump(d, f)


def get(key, default=None):
    return load().get(key, default)


def set_many(mapping):
    """Merge `mapping` into the stored settings and persist."""
    d = load()
    d.update(mapping)
    save(d)
    return d
