"""Download history: append-only JSONL in the user data dir.

One line per finished download; robust to crashes (no lock file, single
writer in practice). Survives cache cleanup by living in ~/.local/share.
"""

import json
import os

DATA_ENV = "MTD_DATA_DIR"
HISTORY = "history.jsonl"


def data_dir():
    d = os.environ.get(DATA_ENV) or os.path.join(
        os.path.expanduser("~"), ".local", "share", "mtd")
    os.makedirs(d, exist_ok=True)
    return d


def history_path():
    return os.path.join(data_dir(), HISTORY)


def record(entry):
    """Append one finished-download record. Never raises to the caller's UI."""
    try:
        with open(history_path(), "a") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def load():
    """All records, newest first. Malformed lines are skipped."""
    out = []
    try:
        with open(history_path()) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except FileNotFoundError:
        return []
    out.reverse()
    return out


def search(text):
    """Records whose name/url/path contain `text` (case-insensitive)."""
    t = text.strip().lower()
    if not t:
        return load()
    return [r for r in load()
            if t in (str(r.get("name", "")) + " " + str(r.get("url", ""))
                     + " " + str(r.get("path", ""))).lower()]


def clear():
    try:
        os.remove(history_path())
    except FileNotFoundError:
        pass
