"""Per-download state sidecar: <final_name>.mtdl.json next to <final_name>.part.

Layout is self-contained so a download can be moved/deleted with its file.
"""

import json
import os
import re
import time
import urllib.parse

VERSION = 1
SIDE = ".mtdl.json"
PART = ".part"

_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(raw, fallback="download"):
    raw = raw.strip().strip(".")
    raw = _UNSAFE.sub("_", raw)
    return raw or fallback


def name_from_url(url):
    path = urllib.parse.urlsplit(url).path
    base = os.path.basename(urllib.parse.unquote(path))
    return safe_name(base)


def state_path(save_dir, final_name):
    return os.path.join(save_dir, final_name + SIDE)


def part_path(save_dir, final_name):
    return os.path.join(save_dir, final_name + PART)


def new_state(url, final_url, total, range_ok, final_name, n, mode="segments"):
    return {
        "version": VERSION,
        "url": url,
        "final_url": final_url,
        "total": total,
        "range_ok": bool(range_ok),
        "final_name": final_name,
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


def scan_resumable(save_dir):
    """Find interrupted downloads in save_dir: a valid sidecar whose .part
    still exists and whose final file does not. Returns [(sidecar_path, st)].

    Sidecars whose download clearly finished (final file present) are pruned.
    """
    found = []
    if not os.path.isdir(save_dir):
        return found
    for fn in sorted(os.listdir(save_dir)):
        if not fn.endswith(SIDE):
            continue
        path = os.path.join(save_dir, fn)
        st = load_state(path)
        if not st or not st.get("final_name"):
            continue
        final = os.path.join(save_dir, st["final_name"])
        part = part_path(save_dir, st["final_name"])
        if os.path.exists(final):
            delete_state(path)  # finished but sidecar was left behind
            continue
        if not os.path.exists(part):
            continue
        found.append((path, st))
    return found


def pick_final_name(url, save_dir, force_new=False):
    """Choose a final filename; return (final_name, resume_state_or_None).

    A matching sidecar resumes an interrupted download; an existing target
    file or .part without sidecar gets a " (n)" suffix.
    """
    base = name_from_url(url)
    if not force_new:
        st = load_state(state_path(save_dir, base))
        if st and st.get("url") == url:
            return st["final_name"], st
    name, i = base, 1
    while (os.path.exists(part_path(save_dir, name))
           or os.path.exists(os.path.join(save_dir, name))):
        stem, dot, ext = base.rpartition(".")
        cand = f"{stem} ({i}){dot}{ext}" if dot else f"{base} ({i})"
        if os.path.exists(part_path(save_dir, cand)) and not os.path.exists(state_path(save_dir, cand)):
            cand = cand  # orphan part; keep deduping
        name, i = cand, i + 1
        if i > 50:
            raise RuntimeError("too many filename collisions")
    return name, None
