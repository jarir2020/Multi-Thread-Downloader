"""HTTP helpers for ranged, retryable downloads. Stdlib only."""

import http.client
import re
import urllib.request

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) MTD/0.1"


class DownloadError(Exception):
    """Fatal-for-task error (4xx, bad responses, network failures)."""


class RangeNotSupported(DownloadError):
    """Server answered 200 to a Range request; fall back to single stream."""


class ProbeResult:
    __slots__ = ("url", "total", "range_ok")

    def __init__(self, url, total, range_ok):
        self.url, self.total, self.range_ok = url, total, range_ok


def _split(url):
    p = urllib.request.urlsplit(url)
    host = p.netloc
    path = p.path or "/"
    if p.query:
        path = f"{path}?{p.query}"
    return host, path, p.scheme == "https"


def _new_conn(url, timeout=60):
    host, path, is_https = _split(url)
    return (http.client.HTTPSConnection(host, timeout=timeout)
            if is_https else http.client.HTTPConnection(host, timeout=timeout)), path


def resolve_final_url(url):
    """Follow redirects with a lightweight probe; return the final URL."""
    try:
        req = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.geturl()
    except urllib.error.HTTPError:
        pass  # 4xx/5xx on HEAD; fall through to GET probe
    except Exception:
        pass
    try:
        req = urllib.request.Request(url, method="GET",
                                     headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as r:
            r.read(0)
            return r.geturl()
    except Exception as e:
        raise DownloadError(f"cannot reach URL: {e}") from e


def probe(url, user_agent=USER_AGENT):
    """Return ProbeResult(url, total, range_ok). total may be None."""
    final = resolve_final_url(url)
    conn, path = _new_conn(final)
    try:
        conn.request("HEAD", path,
                     headers={"User-Agent": user_agent, "Accept-Encoding": "identity"})
        r = conn.getresponse()
        r.read()
        if r.status >= 400:
            raise DownloadError(f"HTTP {r.status} on HEAD")
        total = _int_header(r.getheader("Content-Length"))
        range_ok = "bytes" in (r.getheader("Accept-Ranges") or "")
        if total is None or not range_ok:
            conn.close()
            total2, range_ok2 = _probe_with_ranged_get(final, user_agent, total)
            if total2 is not None:
                total = total2
            range_ok = range_ok or range_ok2
        return ProbeResult(final, total, range_ok)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _int_header(v):
    return int(v) if v and v.isdigit() else None


def _probe_with_ranged_get(url, user_agent, known_total):
    """Ask for bytes=0-0; read total + range support from the response."""
    conn, path = _new_conn(url)
    try:
        conn.request("GET", path, headers={
            "User-Agent": user_agent,
            "Range": "bytes=0-0",
            "Accept-Encoding": "identity"})
        r = conn.getresponse()
        if r.status == 206:
            m = re.match(r"bytes \d+-\d+/(\d+)", r.getheader("Content-Range") or "")
            total = int(m.group(1)) if m else known_total
            r.read()
            return total, True
        if r.status == 200:
            total = _int_header(r.getheader("Content-Length")) or known_total
            r.read()
            return total, False
        r.read()
        raise DownloadError(f"HTTP {r.status} on probe GET")
    finally:
        try:
            conn.close()
        except Exception:
            pass


class RangeStream:
    """Body of a ranged GET. `body.read(n)` returns bytes within [start, end]."""

    def __init__(self, url, start, end, user_agent=USER_AGENT):
        conn, path = _new_conn(url)
        headers = {"User-Agent": user_agent, "Accept-Encoding": "identity"}
        headers["Range"] = f"bytes={start}-{end}" if end is not None else f"bytes={start}-"
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        if resp.status == 416:
            conn.close()
            self.conn, self.body = None, _empty
            self.start, self.end, self.total = start, start, start
            return
        if resp.status == 200:
            if start > 0:
                resp.read()
                conn.close()
                raise RangeNotSupported("server ignored Range")
            self.total = _int_header(resp.getheader("Content-Length"))
            self.conn, self.body, self.start, self.end = conn, resp, start, None
            return
        if resp.status != 206:
            raise DownloadError(f"HTTP {resp.status} for Range {start}-{end}")
        m = re.match(r"bytes (\d+)-(\d+)/(\d+|-)", resp.getheader("Content-Range") or "")
        if not m:
            raise DownloadError("missing Content-Range header on 206")
        self.start, self.end = int(m.group(1)), int(m.group(2))
        self.total = int(m.group(3)) if m.group(3) != "-" else None
        self.conn, self.body = conn, resp

    def read(self, n):
        return self.body.read(n)

    def close(self):
        if self.body is not _empty:
            try:
                self.body.close()
            except Exception:
                pass
        if self.conn:
            try:
                self.conn.close()
            except Exception:
                pass


def parallel_ok(final_url, total, n, user_agent=USER_AGENT):
    """Best-effort check that the server tolerates up to `n` *concurrent*
    ranged GETs (true multi-connection). Fires a few single-byte ranged
    requests in parallel; a definitive "range ignored" answer (HTTP 200 for a
    non-zero offset) means the server won't do parallel ranges, so we fall
    back to a single connection. Transient network errors do NOT force a
    single connection. Returns True (default) unless the server proves it
    cannot honour our ranges."""
    import concurrent.futures

    k = max(1, min(int(n), 4))

    def one(i):
        off = 0 if not total else min(total - 1, (total // k) * i)
        try:
            s = RangeStream(final_url, off, off, user_agent)
            ok = (s.start == off) or (off == 0)   # 206 echo, or 200 at offset 0
            s.close()
            return ok
        except RangeNotSupported:
            return False        # definitive: server ignored our Range
        except Exception:
            return True         # transient; don't punish the download
        finally:
            pass

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=k) as ex:
            results = list(ex.map(one, range(k)))
    except Exception:
        return True
    return all(results)


class _EmptyBody:
    def read(self, n):
        return b""


_empty = _EmptyBody()
