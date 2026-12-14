"""Site grabber: HTTP index listing and FTP directory listing (mocked),
i.e. the "down-them-all" enumeration behind the Grab Site window."""

import http.server
import threading
import unittest
from unittest import mock

from mt.engine import grabber

_ROOT = (b'<html><body>'
         b'<a href="a.pdf">a</a><a href="b.mp4">b</a>'
         b'<a href="sub/">sub</a><a href="index.html">i</a><a href="../">..</a>'
         b'</body></html>')
_SUB = (b'<html><body><a href="c.png">c</a><a href="d.mkv">d</a>'
        b'</body></html>')


class _Index(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        p = self.path.rstrip("/") or "/"
        body = _ROOT if p in ("", "/") else (
            _SUB if p == "/sub" else b"<html>file</html>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _names(entries):
    return [n for (_u, n, _isdir) in entries]


class TestHttpListing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.HTTPServer(("127.0.0.1", 0), _Index)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}/"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_top_level_listing(self):
        got = grabber.list_index(self.base, depth=0)
        # index.html / ".." are skipped; a.pdf, b.mp4, sub/ remain
        self.assertEqual(_names(got), ["a.pdf", "b.mp4", "sub"])
        isdir = {n: d for (_u, n, d) in got}
        self.assertTrue(isdir["sub"])
        self.assertFalse(isdir["a.pdf"])

    def test_depth_recurses_into_subdirs(self):
        got = grabber.list_index(self.base, depth=1)
        self.assertIn("c.png", _names(got))
        self.assertIn("d.mkv", _names(got))

    def test_limit_caps_entries(self):
        got = grabber.list_index(self.base, depth=0, limit=2)
        self.assertEqual(len(got), 2)


class TestFtpListing(unittest.TestCase):
    def _fake_ftp(self):
        """Stateful fake: directory listing depends on the current cwd."""
        f = mock.MagicMock()
        state = {"cwd": "/pub"}
        files = {"/pub": ["sub1", "f2.mp4"], "/pub/sub1": ["g.ts"]}
        subdirs = {"/pub": ["sub1/"], "/pub/sub1": []}

        def _cwd(path):
            state["cwd"] = path
            return "250 OK"

        def _nlst(*a):
            if a and a[0] == "*/":
                return subdirs.get(state["cwd"], [])
            return files.get(state["cwd"], [])

        f.cwd.side_effect = _cwd
        f.nlst.side_effect = _nlst
        f.connect.return_value = "220 OK"
        f.login.return_value = "230 OK"
        f.sendcmd.return_value = "200 OK"
        return f

    def test_ftp_listing_keeps_the_host(self):
        fake = self._fake_ftp()
        with mock.patch.object(grabber, "_ftp_connect", return_value=fake):
            got = grabber.list_index("ftp://ftp.example.com/pub", depth=0)
        urls = [u for (u, _n, _d) in got]
        # the reconstructed URLs must carry the real host, not a default one
        for u in urls:
            self.assertIn("ftp.example.com", u)
        self.assertEqual(_names(got), ["f2.mp4", "sub1"])
        self.assertEqual([d for (_u, _n, d) in got], [False, True])

    def test_ftp_dir_marking_and_recursion(self):
        fake = self._fake_ftp()
        with mock.patch.object(grabber, "_ftp_connect", return_value=fake):
            got = grabber.list_index("ftp://ftp.example.com/pub", depth=1)
        self.assertIn("g.ts", _names(got))
        marked = {n: d for (_u, n, d) in got}
        self.assertTrue(marked["sub1"])
        self.assertFalse(marked["g.ts"])

    def test_is_ftp(self):
        self.assertTrue(grabber.is_ftp("ftp://x/y"))
        self.assertFalse(grabber.is_ftp("http://x/y"))


if __name__ == "__main__":
    unittest.main()
