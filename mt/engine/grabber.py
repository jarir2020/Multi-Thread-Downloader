"""Site grabber: list an index page (HTTP directory listing) or an FTP
directory and download every file it references ("down-them-all").

HTTP: parse the ``<a href>`` links of the index page (Apache autoindex or
any plain listing) and recurse into subdirectories up to ``depth``.
FTP:  ``ftplib`` — list the directory, download files with a resumable
single-connection :class:`FtpTask` (same event protocol as the HTTP Task).
"""

import ftplib
import html
import os
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request
import uuid

from . import net, state
from .task import sha256_file

_HREF = re.compile(r"""<a\s+[^>]*href\s*=\s*["']([^"']+)["']""",
                  re.IGNORECASE)

# names we never treat as "files" worth grabbing from a listing page
_SKIP = {"", ".", "..", "index.html", "index.php"}


def is_ftp(url):
    return url.startswith("ftp://")


# ------------------------------------------------------------------ listing

def list_index(url, depth=0, limit=0):
    """Return a flat list of ``(url, name, is_dir)`` entries found in an
    index page or FTP directory.

    ``depth``: subdirectory levels to descend into (0 = only the files
    directly in that directory). ``limit``: cap on entries (0 = no cap).
    Directories are included (marked) so the UI can show them; callers
    normally download only the non-directory entries.
    """
    url = url.strip()
    if is_ftp(url):
        return _list_ftp(url, depth, limit)
    return _list_http(url, depth, limit)


def _open_page(url):
    req = urllib.request.Request(url, headers={"User-Agent": net.USER_AGENT})
    proxy = net.get_proxy()
    if proxy:
        handler = urllib.request.ProxyHandler(
            {"http": proxy, "https": proxy})
        opener = urllib.request.build_opener(handler)
        with opener.open(req, timeout=30) as r:
            return r.read()
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def _list_http(url, depth, limit):
    out = []

    def walk(u, d):
        if limit and len(out) >= limit:
            return
        page = _open_page(u).decode("utf-8", "replace")
        base = u.rstrip("/")
        for raw in _HREF.findall(page):
            if limit and len(out) >= limit:
                return
            link = html.unescape(raw).split("#", 1)[0]
            if not link or link.startswith(("mailto:", "javascript:", "#")):
                continue
            absu = urllib.parse.urljoin(u, link)
            parts = urllib.parse.urlparse(absu)
            if parts.scheme not in ("http", "https"):
                continue
            is_dir = absu.endswith("/")
            segs = [s for s in parts.path.split("/") if s]
            name = urllib.parse.unquote(segs[-1]) if segs else ""
            if not name or name.lower() in _SKIP:
                continue
            out.append((absu, name, is_dir))
            if is_dir and d > 0:
                walk(absu, d - 1)

    walk(url, depth)
    return out


def _cred_prefix(parts):
    user = parts.username or "anonymous"
    pwd = parts.password or ""
    return f"{user}:{pwd}@" if pwd else f"{user}@"


def _ftp_connect(parts):
    host = parts.hostname or "ftp.example.com"
    port = parts.port or 21
    user = parts.username or "anonymous"
    pwd = parts.password or "anonymous@"
    ftp = ftplib.FTP()
    ftp.connect(host, port, timeout=30)
    ftp.login(user, pwd)
    ftp.sendcmd("TYPE I")
    return ftp


def _ftp_dirs(ftp):
    """Directory names in the cwd (best effort — some servers lack the
    wildcard NLST trick, in which case recursion simply finds nothing)."""
    try:
        return {n.rstrip("/") for n in ftp.nlst("*/")}
    except Exception:
        return set()


def _list_ftp(url, depth, limit):
    parts = urllib.parse.urlsplit(url)
    ftp = _ftp_connect(parts)
    host = parts.hostname or "ftp.example.com"
    hostport = f"{host}:{parts.port}" if parts.port else host
    out = []
    try:
        def walk(d, level):
            if limit and len(out) >= limit:
                return
            if d and d != "/":
                ftp.cwd(d)
            dirs = _ftp_dirs(ftp)
            for n in sorted(ftp.nlst() or []):
                if n in (".", ".."):
                    continue
                if limit and len(out) >= limit:
                    break
                remote = (f"{d.rstrip('/')}/{n}"
                          if d not in ("", "/") else f"/{n}")
                is_dir = n in dirs
                out.append((f"ftp://{_cred_prefix(parts)}{hostport}{remote}",
                            n, is_dir))
                if is_dir and level > 0:
                    walk(remote, level - 1)

        walk(parts.path or "/", depth)
    finally:
        try:
            ftp.quit()
        except Exception:
            pass
    return out


# ------------------------------------------------------------------- task

class FtpTask:
    """Duck-typed sibling of :class:`mt.engine.task.Task` for ftp:// URLs.

    One connection, resumable (RETR restpos + sidecar offset). Emits the
    same event tuples on ``q``: start / progress / paused / resumed /
    done / failed.
    """

    def __init__(self, url, save_dir, q=None, name_hint=None):
        import queue as _q
        self.url = url
        self.id = url
        self.q = q if q is not None else _q.Queue()
        self.token = uuid.uuid4().hex
        self.save_dir = os.path.abspath(save_dir)
        self.name_hint = name_hint
        self.total = None
        self.final_name = None
        self.mode = "ftp"
        self.range_ok = True            # resumable via RETR restpos
        self.parallel_supported = None  # single connection by protocol
        self.error = None
        self.sha256 = None
        self.part = state.part_path(self.token)
        self.state_path = state.state_path(self.token)

        self._stop = threading.Event()
        self._paused = threading.Event()
        self._finished = threading.Event()
        self._started_at = None

    # --- control -----------------------------------------------------

    def running(self):
        return (self._started_at is not None and not self._finished.is_set()
                and not self._stop.is_set())

    def start(self):
        if self._started_at is None:
            self._started_at = time.time()
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def pause(self):
        if not self._finished.is_set():
            self._paused.set()

    def resume(self):
        if not self._finished.is_set():
            self._paused.clear()

    def cancel(self):
        self._stop.set()
        self._paused.clear()
        self._cleanup()
        self._finished.set()

    # --- views (Connections window) -----------------------------------

    @property
    def connections_used(self):
        return 1

    def connections_view(self):
        total = self.total or 0
        done = self.progress_bytes()
        if self._finished.is_set():
            st = "canceled" if self._stop.is_set() else "done"
        elif self._paused.is_set():
            st = "paused"
        else:
            st = "active" if self._started_at else "waiting"
        return [{"idx": 1, "start": 0, "end": total - 1 if total else 0,
                 "done": done, "span": total,
                 "pct": (100.0 * done / total) if total else 0.0,
                 "speed": 0.0, "state": st}]

    def merge_view(self):
        if self._finished.is_set():
            return {"state": "canceled" if self._stop.is_set() else "done",
                    "all_done": True, "dest": self.final_name or ""}
        return {"state": "pending", "all_done": False, "dest": ""}

    def progress_bytes(self):
        try:
            return os.path.getsize(self.part)
        except OSError:
            return 0

    # --- internals -----------------------------------------------------

    def _emit(self, etype, **kw):
        self.q.put((etype, self, kw))

    def _persist(self, written):
        state.save_state(self.state_path,
                         {"url": self.url, "token": self.token,
                          "save_dir": self.save_dir,
                          "total": self.total, "ftp_offset": written})

    def _resume_offset(self):
        st = state.load_state(self.state_path)
        return (st or {}).get("ftp_offset", 0)

    def _cleanup(self):
        state.delete_state(self.state_path)
        try:
            os.remove(self.part)
        except OSError:
            pass

    def _ftp_stream(self, ftp, fname, fd, rest):
        """Download ``fname`` into fd from byte ``rest`` (os.pwrite).
        Pause/cancel are honored mid-transfer by the sink callback.
        Returns the new size of the part file."""
        pos = [rest]
        last = [time.time()]

        def sink(chunk):
            if self._stop.is_set():
                raise _FTPAbort()
            if self._paused.is_set():
                self._emit("paused")
                while self._paused.is_set() and not self._stop.is_set():
                    time.sleep(0.2)
                if self._stop.is_set():
                    raise _FTPAbort()
                self._emit("resumed")
            os.pwrite(fd, chunk, pos[0])
            pos[0] += len(chunk)
            now = time.time()
            if now - last[0] > 0.5:
                last[0] = now
                self._emit("progress", bytes=pos[0], ts=now)

        ftp.retrbinary(f"RETR {fname}", sink, restpos=rest)
        os.fsync(fd)
        self._persist(pos[0])
        return pos[0]

    def _run(self):
        parts = urllib.parse.urlsplit(self.url)
        # RETR needs the *remote* file name (from the URL); the local
        # destination name may differ (dedupe suffix, name_hint, …).
        remote = urllib.parse.unquote(
            parts.path.rstrip("/").rsplit("/", 1)[-1]) or "file"
        try:
            ftp = _ftp_connect(parts)
        except (ftplib.all_errors, OSError) as e:
            self.error = f"FTP connect failed: {e}"
            self._finished.set()
            self._emit("failed", error=self.error)
            return
        if self._stop.is_set():          # canceled before the worker ran
            return
        self.final_name = state.pick_final_name(
            self.url, self.save_dir, preferred=self.name_hint)

        rest = self._resume_offset() if _part_exists(self.part) else 0
        fd = os.open(self.part, os.O_CREAT | os.O_WRONLY, 0o644)
        try:
            with ftp:
                self.total = ftp.size(remote)
                self._emit("start", total=self.total, mode="ftp",
                           range_ok=True, final_name=self.final_name)
                self._ftp_stream(ftp, remote, fd, rest)
        except _FTPAbort:
            self._cleanup()
            self._finished.set()
            self._emit("failed", error="canceled")
            return
        except (ftplib.all_errors, OSError) as e:
            self.error = str(e)
            self._finished.set()
            self._emit("failed", error=self.error)
            return
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        self._finish()

    def _finish(self):
        if self.total and self.progress_bytes() != self.total:
            self.error = (f"incomplete: {self.progress_bytes()}/{self.total} "
                          f"bytes")
            self._emit("failed", error=self.error)
            return False
        final = os.path.join(self.save_dir, self.final_name)
        os.makedirs(self.save_dir, exist_ok=True)
        self.sha256 = sha256_file(self.part)
        shutil.move(self.part, final)
        state.delete_state(self.state_path)
        dur = time.time() - (self._started_at or time.time())
        self._finished.set()
        self._emit("done", path=final, total=self.total, seconds=dur,
                    sha256=self.sha256)
        return True


class _FTPAbort(Exception):
    """Raised from the sink when stop/cancel is requested mid-transfer."""


def _part_exists(path):
    """True if a previous attempt left a non-empty part file for this job."""
    try:
        return os.path.getsize(path) > 0
    except OSError:
        return False
