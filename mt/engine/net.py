"""HTTP helpers for ranged, retryable downloads. Stdlib only."""

import http.client
import http.cookiejar
import re
import urllib.error
import urllib.request

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) MTD/0.1"

# Process-wide proxy (host, port) — None when direct. Set via set_proxy().
_PROXY = {"host": None, "port": None}


def set_proxy(proxy_url):
    """Configure the process-wide proxy: "host:port", "http://host:port",
    or ""/None for direct. HTTPS traffic is tunnelled (CONNECT); plain HTTP
    is forwarded (absolute-form requests) — http.client handles both."""
    global _PROXY
    u = (proxy_url or "").strip()
    if not u:
        _PROXY = {"host": None, "port": None}
        return
    p = urllib.request.urlsplit(u if "://" in u else "http://" + u)
    if not p.hostname:
        return
    _PROXY = {"host": p.hostname, "port": p.port or (443 if p.scheme in ("https", "socks5") else 80)}


def get_proxy():
    return None if _PROXY["host"] is None else f"{_PROXY['host']}:{_PROXY['port']}"


# Process-wide cookie jar. Populated by resolve_final_url() as it walks
# redirects (via HTTPCookieProcessor) and read back by the ranged GETs, so a
# download that first sets a session cookie keeps it on every segment.
_COOKIES = http.cookiejar.CookieJar()


def cookie_header_for(url):
    """The Cookie header value we should send for `url` ('' when we hold
    none for that host)."""
    try:
        req = urllib.request.Request(url)
        _COOKIES.add_cookie_header(req)          # mutates req, returns None
        return req.get_header("Cookie") or ""
    except Exception:
        return ""


def clear_cookies():
    """Forget every cookie collected so far (e.g. after a session lapses)."""
    try:
        _COOKIES.clear()
    except Exception:
        _COOKIES._cookies.clear()


class DownloadError(Exception):
    """Fatal-for-task error (4xx, bad responses, network failures)."""


class RangeNotSupported(DownloadError):
    """Server answered 200 to a Range request; fall back to single stream."""


class JsGateError(DownloadError):
    """Server returned a browser/JS challenge page instead of a file."""


_JS_GATE_MARKER = ("checking your browser", "c_token", "__cfchallenge",
                   "recaptcha", "are you a robot", "js is required",
                   "javascript is required", "enable cookies",
                   "proof of work", "cf-chl")


def _looks_like_js_gate(status, body):
    """True when a 4xx/5xx response is a 'prove you're a browser' page
    rather than an ordinary error. Cheap, marker-based — no JS engine."""
    if status not in (401, 403, 407, 429, 500, 501, 502, 503, 504):
        return False
    head = (body or b"")[:4000].decode("utf-8", "ignore").lower()
    return any(m in head for m in _JS_GATE_MARKER)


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
    if not _PROXY["host"]:
        return (http.client.HTTPSConnection(host, timeout=timeout)
                if is_https else http.client.HTTPConnection(host, timeout=timeout)), path, None

    ph, pp = _PROXY["host"], _PROXY["port"]
    real_port = host.split(":")[-1] if ":" in host else (443 if is_https else 80)
    real_host = host.rsplit(":", 1)[0]
    if is_https:
        import ssl
        conn = http.client.HTTPSConnection(ph, pp, timeout=timeout,
                                           context=ssl.create_default_context())
        conn.set_tunnel(real_host, int(real_port))     # CONNECT tunnel
        return conn, path, None
    # plain HTTP through proxy: absolute-form request-target + real Host header
    conn = http.client.HTTPConnection(ph, pp, timeout=timeout)
    scheme = "https" if is_https else "http"
    return conn, f"{scheme}://{host}{path}", host


def resolve_final_url(url):
    """Follow redirects (and session cookies) with a lightweight probe;
    return the final URL. Cookies learned during the walk are kept in the
    process jar and replayed by the ranged GETs."""
    handlers = [urllib.request.HTTPCookieProcessor(_COOKIES)]
    if _PROXY["host"]:
        handlers.append(urllib.request.ProxyHandler(
            {"http": get_proxy(), "https": get_proxy()}))
    opener = urllib.request.build_opener(*handlers)

    def _open(req):
        return opener.open(req, timeout=20)

    try:
        req = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": USER_AGENT})
        with _open(req) as r:
            return r.geturl()
    except urllib.error.HTTPError:
        pass  # 4xx/5xx on HEAD; fall through to the GET probe
    except Exception:
        pass
    try:
        req = urllib.request.Request(url, method="GET",
                                     headers={"User-Agent": USER_AGENT})
        with _open(req) as r:
            r.read(0)
            return r.geturl()
    except urllib.error.HTTPError as e:
        try:
            body = e.read(4000)
        except Exception:
            body = b""
        if _looks_like_js_gate(e.code, body):
            raise JsGateError(
                "this site serves a JavaScript browser check instead of the "
                "file; MTD downloads raw bytes and cannot run that script. "
                "Open the page in your browser and use the MTD extension to "
                "send the link to the manager (or copy the final file URL "
                "it downloads).") from e
        raise DownloadError(f"cannot reach URL: HTTP {e.code}") from e
    except Exception as e:
        raise DownloadError(f"cannot reach URL: {e}") from e


def probe(url, user_agent=USER_AGENT):
    """Return ProbeResult(url, total, range_ok). total may be None."""
    final = resolve_final_url(url)
    conn, target, host_hdr = _new_conn(final)
    hdrs = {"User-Agent": user_agent, "Accept-Encoding": "identity"}
    if host_hdr:
        hdrs["Host"] = host_hdr
    ck = cookie_header_for(final)
    if ck:
        hdrs["Cookie"] = ck
    try:
        conn.request("HEAD", target, headers=hdrs)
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
    conn, target, host_hdr = _new_conn(url)
    hdrs = {"User-Agent": user_agent,
            "Range": "bytes=0-0", "Accept-Encoding": "identity"}
    if host_hdr:
        hdrs["Host"] = host_hdr
    ck = cookie_header_for(url)
    if ck:
        hdrs["Cookie"] = ck
    try:
        conn.request("GET", target, headers=hdrs)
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
        body = r.read()
        if _looks_like_js_gate(r.status, body):
            raise JsGateError(
                "this site serves a JavaScript browser check instead of the "
                "file; MTD cannot run that script.")
        raise DownloadError(f"HTTP {r.status} on probe GET")
    finally:
        try:
            conn.close()
        except Exception:
            pass


class RangeStream:
    """Body of a ranged GET. `body.read(n)` returns bytes within [start, end]."""

    def __init__(self, url, start, end, user_agent=USER_AGENT):
        conn, target, host_hdr = _new_conn(url)
        headers = {"User-Agent": user_agent, "Accept-Encoding": "identity"}
        headers["Range"] = f"bytes={start}-{end}" if end is not None else f"bytes={start}-"
        if host_hdr:
            headers["Host"] = host_hdr
        ck = cookie_header_for(url)
        if ck:
            headers["Cookie"] = ck
        conn.request("GET", target, headers=headers)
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
            body = resp.read(4000)
            if _looks_like_js_gate(resp.status, body):
                conn.close()
                raise JsGateError(
                    "this site serves a JavaScript browser check instead of "
                    "the file; MTD cannot run that script.")
            conn.close()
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
