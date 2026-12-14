import json
import tempfile
import unittest
import urllib.request

from mt.bridge import Bridge


class TestBridge(unittest.TestCase):
    def _start(self, **kw):
        self.calls = []

        def on_download(payload):
            self.calls.append(payload)
            return {"name": "ok"}

        b = Bridge(on_download, port=0)   # ephemeral port
        b.start()
        self.addCleanup(b.stop)
        return b

    def test_health(self):
        b = self._start()
        with urllib.request.urlopen(f"http://127.0.0.1:{b.port}/health") as r:
            self.assertEqual(json.loads(r.read())["ok"], True)

    def test_download_posts(self):
        b = self._start()
        req = urllib.request.Request(
            f"http://127.0.0.1:{b.port}/download",
            data=json.dumps({"url": "http://x/f.zip", "connections": 16}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req) as r:
            out = json.loads(r.read())
        self.assertTrue(out["ok"])
        self.assertEqual(self.calls[0]["url"], "http://x/f.zip")
        self.assertEqual(self.calls[0]["connections"], 16)

    def test_bad_payload_rejected(self):
        b = self._start()
        req = urllib.request.Request(
            f"http://127.0.0.1:{b.port}/download",
            data=b"{}", headers={"Content-Type": "application/json"},
            method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req)
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
