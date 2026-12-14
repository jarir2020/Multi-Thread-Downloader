"""Proxy support: config parsing + a real forwarding HTTP proxy round-trip."""
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import urlsplit

from mt.engine import net
from mt.engine.task import Task
from tests.test_task import RangeHandler, SIZE, content


def _start_http_proxy():
    """A minimal single-use forwarding proxy for plain-HTTP (absolute-form)
    requests: enough for http.client's proxy mode and urllib's ProxyHandler."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    port = srv.getsockname()[1]
    stop = []

    def handle(client):
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = client.recv(65536)
            if not chunk:
                return
            data += chunk
        head, body = data.split(b"\r\n\r\n", 1)
        lines = head.decode("latin1").split("\r\n")
        method, abs_url, _ver = lines[0].split(" ", 2)
        u = urlsplit(abs_url)
        host, _, oport = u.netloc.partition(":")
        target = u.path + ("?" + u.query if u.query else "")
        fwd_headers = "\r\n".join(
            h for h in lines[1:]
            if not h.lower().startswith(("proxy-connection",)))
        orig = socket.create_connection((host, int(oport or 80)))
        orig.sendall(f"{method} {target} HTTP/1.1\r\nHost: {u.netloc}\r\n{fwd_headers}\r\n\r\n".encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            c2 = orig.recv(65536)
            if not c2:
                break
            resp += c2
        rh, rbody = resp.split(b"\r\n\r\n", 1)
        cl = 0
        for h in rh.decode("latin1").split("\r\n")[1:]:
            if h.lower().startswith("content-length:"):
                cl = int(h.split(":", 1)[1].strip())
        while len(rbody) < cl:
            c3 = orig.recv(65536)
            if not c3:
                break
            rbody += c3
        client.sendall(rh + b"\r\n\r\n" + rbody[:cl])
        client.close()
        orig.close()

    def serve():
        srv.settimeout(0.5)
        while not stop:
            try:
                c, _ = srv.accept()
            except socket.timeout:
                continue
            threading.Thread(target=handle, args=(c,), daemon=True).start()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    return port, lambda: (stop.append(1), srv.close())


class TestProxyConfig(unittest.TestCase):
    def tearDown(self):
        net.set_proxy("")

    def test_roundtrip(self):
        net.set_proxy("http://1.2.3.4:8080")
        self.assertEqual(net.get_proxy(), "1.2.3.4:8080")

    def test_default_ports(self):
        net.set_proxy("http://myproxy")
        self.assertEqual(net.get_proxy(), "myproxy:80")
        net.set_proxy("https://myproxy")
        self.assertEqual(net.get_proxy(), "myproxy:443")

    def test_blank_is_direct(self):
        net.set_proxy("http://x:1")
        net.set_proxy("")
        self.assertIsNone(net.get_proxy())

    def test_new_conn_uses_proxy_for_plain_http(self):
        net.set_proxy("http://p:9")
        conn, target, host_hdr = net._new_conn("http://example.com/f")
        # the connection opens to the proxy; the target is the absolute URL
        self.assertEqual((conn.host, conn.port), ("p", 9))
        self.assertEqual(target, "http://example.com/f")
        self.assertEqual(host_hdr, "example.com")


class TestProxyFunctional(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http_server_start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/f.bin"
        cls.proxy_port, cls.stop_proxy = _start_http_proxy()

    @classmethod
    def tearDownClass(cls):
        cls.stop_proxy()
        cls.server.shutdown()

    def setUp(self):
        self._wd = tempfile.mkdtemp()
        self._p = mock.patch.dict(os.environ, {"MTD_WORKDIR": self._wd})
        self._p.start()

    def tearDown(self):
        self._p.stop()
        net.set_proxy("")

    def test_download_through_proxy(self):
        d = tempfile.mkdtemp()
        net.set_proxy(f"127.0.0.1:{self.proxy_port}")
        t = Task(self.url, d, n=2, force_new=True)
        self.assertTrue(t.start())
        self.assertEqual(open(os.path.join(d, "f.bin"), "rb").read(),
                         content(0, SIZE))

    def test_direct_still_works_without_proxy(self):
        net.set_proxy("")
        d = tempfile.mkdtemp()
        t = Task(self.url, d, n=2, force_new=True)
        self.assertTrue(t.start())
        self.assertEqual(open(os.path.join(d, "f.bin"), "rb").read(),
                         content(0, SIZE))


def http_server_start():
    import http.server
    srv = http.server.HTTPServer(("127.0.0.1", 0), RangeHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    unittest.main()
