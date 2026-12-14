"""Cookie handling + JS-gate detection in the HTTP layer (local servers,
no external network needed)."""

import http.server
import threading
import unittest

from mt.engine import net

SIZE = 64 << 10  # 64 KiB


def content(offset, n):
    base = int.from_bytes(offset.to_bytes(4, "big"), "big")
    return bytes(((base + i) % 256) for i in range(n))


class JsGateHandler(http.server.BaseHTTPRequestHandler):
    """Always answer 503 with a 'Checking your browser' JS-challenge page."""

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(503)
        self.send_header("Content-Type", "text/html")
        self.end_headers()

    def do_GET(self):
        body = (b"<!DOCTYPE html><title>Checking your browser ...</title>"
                b"<script>var c_token = 'solve-this-pow';</script>")
        self.send_response(503)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Plain503Handler(http.server.BaseHTTPRequestHandler):
    """A plain 503 with no browser markers — must stay a normal DownloadError."""

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(503)
        self.end_headers()

    def do_GET(self):
        body = b"Service Unavailable"
        self.send_response(503)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class CookieGateHandler(http.server.BaseHTTPRequestHandler):
    """/gate -> 302 /file + Set-Cookie. /file requires the sid cookie."""

    def log_message(self, *a):
        pass

    def _cookie_ok(self):
        return "sid=abc" in (self.headers.get("Cookie") or "")

    def _gate(self):
        self.send_response(302)
        self.send_header("Location", "/file")
        self.send_header("Set-Cookie", "sid=abc; Path=/")
        self.end_headers()

    def do_HEAD(self):
        if self.path == "/gate":
            self._gate()
            return
        if not self._cookie_ok():
            self.send_response(503)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(SIZE))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()

    def do_GET(self):
        if self.path == "/gate":
            self._gate()
            return
        if not self._cookie_ok():
            body = b"forbidden"
            self.send_response(503)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        rng = self.headers.get("Range")
        if rng:
            s, e = rng.replace("bytes=", "").split("-")
            s = int(s)
            e = int(e) if e else SIZE - 1
            e = min(e, SIZE - 1)
            total = e - s + 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {s}-{e}/{SIZE}")
            self.send_header("Content-Length", str(total))
            self.end_headers()
            self.wfile.write(content(s, total))
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(SIZE))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            self.wfile.write(content(0, SIZE))


class TestJsGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js_server = http.server.HTTPServer(("127.0.0.1", 0), JsGateHandler)
        threading.Thread(target=cls.js_server.serve_forever, daemon=True).start()
        cls.js_url = f"http://127.0.0.1:{cls.js_server.server_address[1]}/file"
        cls.p_server = http.server.HTTPServer(("127.0.0.1", 0), Plain503Handler)
        threading.Thread(target=cls.p_server.serve_forever, daemon=True).start()
        cls.p_url = f"http://127.0.0.1:{cls.p_server.server_address[1]}/file"
        cls.ck_server = http.server.HTTPServer(("127.0.0.1", 0), CookieGateHandler)
        threading.Thread(target=cls.ck_server.serve_forever, daemon=True).start()
        cls.gate_url = f"http://127.0.0.1:{cls.ck_server.server_address[1]}/gate"
        cls.file_url = f"http://127.0.0.1:{cls.ck_server.server_address[1]}/file"

    @classmethod
    def tearDownClass(cls):
        for s in (cls.js_server, cls.p_server, cls.ck_server):
            s.shutdown()

    def setUp(self):
        net.clear_cookies()

    def test_js_gate_raises_jsgateerror(self):
        with self.assertRaises(net.JsGateError):
            net.probe(self.js_url)

    def test_plain_503_stays_downloaderror(self):
        try:
            net.probe(self.p_url)
            self.fail("probe should have failed")
        except net.JsGateError:
            self.fail("a plain 503 must not be misread as a JS gate")
        except net.DownloadError:
            pass  # expected

    def test_cookie_gated_probe_succeeds(self):
        pr = net.probe(self.gate_url)
        self.assertTrue(pr.url.endswith("/file"))
        self.assertTrue(pr.range_ok)
        self.assertEqual(pr.total, SIZE)

    def test_ranged_get_replays_cookie(self):
        net.probe(self.gate_url)          # populate the cookie jar
        s = net.RangeStream(self.file_url, 0, 3)
        self.assertEqual(s.read(4), content(0, 4))
        s.close()


if __name__ == "__main__":
    unittest.main()
