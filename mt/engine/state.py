"""Download state.

All partial work happens in a global working dir (default ~/.cache/mtd), so
user folders (e.g. ~/Downloads) only ever receive finished files:

    <workdir>/<token>.part        -- the in-progress file (preallocated)
    <workdir>/<token>.mtdl.json   -- the sidecar (offsets + destination)

On completion the part is moved into the destination dir under its final
name and both cache entries are removed.
"""

import json
import os
import re
import time
import urllib.parse

VERSION = 2
SIDE = ".mtdl.json"
PART = ".part"
WORKDIR_ENV = "MTD_WORKDIR"

_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(raw, fallback="download"):
    raw = raw.strip().strip(".")
    raw = _UNSAFE.sub("_", raw)
    return raw or fallback


def name_from_url(url):
    path = urllib.parse.urlsplit(url).path
    base = os.path.basename(urllib.parse.unquote(path))
    return safe_name(base)


def workdir():
    """Persistent working dir for in-progress parts + sidecars."""
    env = os.environ.get(WORKDIR_ENV)
    if env:
        d = os.path.abspath(env)
    else:
        base = os.environ.get("XDG_CACHE_HOME") or \
            os.path.join(os.path.expanduser("~"), ".cache")
        d = os.path.join(base, "mtd")
    os.makedirs(d, exist_ok=True)
    return d


def state_path(token):
    return os.path.join(workdir(), token + SIDE)


def part_path(token):
    return os.path.join(workdir(), token + PART)


def new_state(url, final_url, total, range_ok, final_name, n, mode,
              token, save_dir):
    return {
        "version": VERSION,
        "token": token,
        "url": url,
        "final_url": final_url,
        "total": total,
        "range_ok": bool(range_ok),
        "final_name": final_name,
        "save_dir": save_dir,
        "mode": mode,
        "n": n,
        "resume": [0] * n if mode == "segments" else [],
        "single_offset": 0 if mode == "single" else None,
        "started": time.time(),
        "status": "downloading",
    }


def save_state(path, st):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_state(path):
    try:
        with open(path) as f:
            st = json.load(f)
        if st.get("version") != VERSION:
            return None
        return st
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def delete_state(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def prune(st):
    """Remove a finished/stale cache entry (part + sidecar)."""
    delete_state(state_path(st["token"]))
    try:
        os.remove(part_path(st["token"]))
    except OSError:
        pass


def scan_resumable():
    """Find interrupted downloads in the workdir: a valid sidecar whose .part
    still exists and whose destination final file does not.

    Returns [(sidecar_path, st)]; finished-or-orphaned entries are pruned.
    """
    found = []
    wd = os.environ.get(WORKDIR_ENV)
    base = os.path.abspath(wd) if wd else workdir()
    if not os.path.isdir(base):
        return found
    for fn in sorted(os.listdir(base)):
        if not fn.endswith(SIDE):
            continue
        path = os.path.join(base, fn)
        st = load_state(path)
        if not st or not st.get("token") or not st.get("final_name"):
            continue
        part = part_path(st["token"])
        final = os.path.join(st.get("save_dir") or "", st["final_name"])
        if final and os.path.exists(final):
            prune(st)  # finished but cache entry was left behind
            continue
        if not os.path.exists(part):
            prune(st)  # part vanished; nothing to resume
            continue
        found.append((path, st))
    return found


def find_by_url(url):
    """First resumable sidecar matching `url` — (path, st) or (None, None)."""
    for path, st in scan_resumable():
        if st.get("url") == url:
            return path, st
    return None, None


def pick_final_name(url, save_dir, preferred=None):
    """Destination filename, deduped against existing files in save_dir.

    ``preferred`` (e.g. the browser's original filename) is used instead of
    the URL-derived name when given."""
    base = preferred or name_from_url(url)
    name, i = base, 1
    while os.path.exists(os.path.join(save_dir, name)):
        stem, dot, ext = base.rpartition(".")
        name = f"{stem} ({i}){dot}{ext}" if dot else f"{base} ({i})"
        i += 1
        if i > 50:
            raise RuntimeError("too many filename collisions")
    return name
