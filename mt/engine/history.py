"""Download history backed by SQLite (persisted across runs).

The legacy append-only JSONL file (history.jsonl) is imported once into the
database on first use, then the DB is the single source of truth. The public
API is unchanged: record() / load() / search() / clear() / drop(). ``search``
is a SQL query over name/url/path, so it works across arbitrarily many runs.
"""

import json
import os
import sqlite3
import time
import urllib.parse

DATA_ENV = "MTD_DATA_DIR"
DB = "history.db"
_LEGACY = "history.jsonl"
_COLS = ("ts", "url", "name", "path", "total", "seconds", "sha256")


def data_dir():
    d = os.environ.get(DATA_ENV) or os.path.join(
        os.path.expanduser("~"), ".local", "share", "mtd")
    os.makedirs(d, exist_ok=True)
    return d


def db_path():
    return os.path.join(data_dir(), DB)


def legacy_path():
    return os.path.join(data_dir(), _LEGACY)


def _conn():
    c = sqlite3.connect(db_path())
    c.row_factory = sqlite3.Row
    c.execute(
        "CREATE TABLE IF NOT EXISTS downloads ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, url TEXT, "
        "name TEXT, path TEXT, total INTEGER, seconds REAL, sha256 TEXT)")
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_dl_ts ON downloads(ts)")
    c.execute(
        "CREATE TABLE IF NOT EXISTS url_conns ("
        "host TEXT PRIMARY KEY, conns INTEGER NOT NULL, updated_at REAL)")
    _migrate(c)
    return c


def _row_to_dict(r):
    return {k: r[k] for k in ("ts", "url", "name", "path", "total",
                               "seconds", "sha256")}


def _migrate(c):
    """One-time import of the legacy JSONL (idempotent, then the file is
    moved aside so it's never double-counted)."""
    src = legacy_path()
    if not os.path.exists(src):
        return
    n = c.execute("SELECT COUNT(*) AS n FROM downloads").fetchone()["n"]
    rows = []
    with open(src) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            rows.append(tuple(rec.get(k) for k in _COLS))
    if rows:
        c.executemany("INSERT INTO downloads (ts, url, name, path, total, "
                       "seconds, sha256) VALUES (?,?,?,?,?,?,?)", rows)
        c.commit()
    # consume the legacy file (only when we imported something or it's empty)
    try:
        os.replace(src, src + ".imported")
    except OSError:
        pass


def record(entry):
    """Insert one finished-download record. Never raises to the caller's UI."""
    try:
        c = _conn()
        c.execute(
            "INSERT INTO downloads (ts, url, name, path, total, seconds, "
            "sha256) VALUES (?,?,?,?,?,?,?)",
            (entry.get("ts") or time.time(), entry.get("url"),
             entry.get("name"), entry.get("path"), entry.get("total"),
             entry.get("seconds"), entry.get("sha256") or ""))
        c.commit()
        c.close()
    except sqlite3.Error:
        pass


def load():
    """All records, newest first."""
    try:
        c = _conn()
        rows = c.execute(
            "SELECT ts, url, name, path, total, seconds, sha256 "
            "FROM downloads ORDER BY ts DESC, id DESC").fetchall()
        c.close()
        return [_row_to_dict(r) for r in rows]
    except sqlite3.Error:
        return []


def search(text):
    """Records whose name/url/path contain `text` (case-insensitive);
    blank text returns everything. Works across all runs (indexed DB)."""
    t = (text or "").strip()
    if not t:
        return load()
    like = f"%{t.lower()}%"
    try:
        c = _conn()
        rows = c.execute(
            "SELECT ts, url, name, path, total, seconds, sha256 "
            "FROM downloads WHERE lower(name) LIKE ? OR lower(url) LIKE ? "
            "OR lower(path) LIKE ? ORDER BY ts DESC, id DESC",
            (like, like, like)).fetchall()
        c.close()
        return [_row_to_dict(r) for r in rows]
    except sqlite3.Error:
        return load()


def clear():
    try:
        c = _conn()
        c.execute("DELETE FROM downloads")
        c.commit()
        c.close()
    except sqlite3.Error:
        pass


def drop(urls):
    """Remove records whose URL is in `urls`. Returns the count removed."""
    urls = [u for u in (urls or []) if u]
    if not urls:
        return 0
    try:
        c = _conn()
        cur = c.execute(
            "DELETE FROM downloads WHERE url IN (%s)" % ",".join("?" * len(urls)),
            urls)
        c.commit()
        n = cur.rowcount
        c.close()
        return n
    except sqlite3.Error:
        return 0


# ---------- per-URL (host) default connections ----------

def _host_of(url):
    """The server part of a URL — where connection behaviour actually lives.
    scheme://host[:port], so http://x and ftp://x are distinct memories."""
    p = urllib.parse.urlsplit(url or "")
    if not p.netloc:
        return None
    return f"{p.scheme}://{p.netloc}"


def url_conns_remember(url, conns):
    """Remember the default connection count for a URL's host (last write
    wins). Never raises to the caller."""
    try:
        conns = int(conns)
    except (TypeError, ValueError):
        return
    host = _host_of(url)
    if not host or conns < 1:
        return
    try:
        c = _conn()
        c.execute(
            "INSERT INTO url_conns (host, conns, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(host) DO UPDATE SET conns=excluded.conns, "
            "updated_at=excluded.updated_at",
            (host, conns, time.time()))
        c.commit()
        c.close()
    except sqlite3.Error:
        pass


def url_conns_recall(url):
    """The remembered default connection count for a URL's host, or None."""
    host = _host_of(url)
    if not host:
        return None
    try:
        c = _conn()
        row = c.execute(
            "SELECT conns FROM url_conns WHERE host = ?", (host,)).fetchone()
        c.close()
        return int(row["conns"]) if row else None
    except sqlite3.Error:
        return None


def url_conns_clear():
    try:
        c = _conn()
        c.execute("DELETE FROM url_conns")
        c.commit()
        c.close()
    except sqlite3.Error:
        pass
