"""Engine tests against a local range-capable HTTP server (no network needed)."""

import http.server
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from mt.engine import Task
from mt.engine import net
from mt.engine import bandwidth
from mt.engine import state as mstate

SIZE = 16 << 20        # 16 MiB
CHUNK = 65536
THROTTLE = 0.015       # seconds per chunk on the server side


def content(offset, n):
    base = int.from_bytes(offset.to_bytes(4, "big"), "big")
    return bytes(((base + i) % 256) for i in range(n))


class RangeHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", str(SIZE))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()

    def do_GET(self):
        rng = self.headers.get("Range")
        if rng:
            s, e = rng.replace("bytes=", "").split("-")
            s = int(s)
            e = int(e) if e else SIZE - 1
            e = min(e, SIZE - 1)
            if s > e:
                self.send_response(416)
                self.end_headers()
                return
            total = e - s + 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {s}-{e}/{SIZE}")
            self.send_header("Content-Length", str(total))
            self.end_headers()
            for off in range(s, e + 1, CHUNK):
                self.wfile.write(content(off, min(CHUNK, e + 1 - off)))
                time.sleep(THROTTLE)
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(SIZE))
            self.end_headers()
            for off in range(0, SIZE, CHUNK):
                self.wfile.write(content(off, CHUNK))
                time.sleep(THROTTLE)


class NoRangeHandler(http.server.BaseHTTPRequestHandler):
    """A server that ignores Range: always 200 + full body, no Accept-Ranges."""

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", str(SIZE))
        self.end_headers()

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(SIZE))
        self.end_headers()
        for off in range(0, SIZE, CHUNK):
            self.wfile.write(content(off, CHUNK))


class TestTask(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), RangeHandler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/f.bin"
        cls.nor_server = http.server.HTTPServer(("127.0.0.1", 0), NoRangeHandler)
        threading.Thread(target=cls.nor_server.serve_forever, daemon=True).start()
        cls.url_nor = f"http://127.0.0.1:{cls.nor_server.server_address[1]}/f.bin"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.nor_server.shutdown()

    def setUp(self):
        # each test gets its own workdir so partials/sidecars never cross
        self._wd = tempfile.mkdtemp()
        self._patcher = mock.patch.dict(os.environ, {"MTD_WORKDIR": self._wd})
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        bandwidth.set_global_limit_kbps(0, persist=False)   # never leak a cap

    def expected(self, d):
        return open(os.path.join(d, "f.bin"), "rb").read()

    def test_global_limit_throttles_download(self):
        """A 2 MiB/s GLOBAL cap must dominate a 16 MiB transfer on a fast
        localhost, even with the per-download limit unset."""
        bandwidth.set_global_limit_kbps(2 * 1024, persist=False)  # 2 MiB/s
        d = tempfile.mkdtemp()
        t = Task(self.url, d, n=2, force_new=True)  # per-task limit = 0
        th = threading.Thread(target=t.start, daemon=True)
        t0 = time.time()
        th.start()
        th.join(timeout=120)
        dur = time.time() - t0
        self.assertFalse(th.is_alive(), "throttled download did not finish")
        self.assertGreaterEqual(dur, 6.5,
                                f"global cap not enforced (finished in {dur:.1f} s)")
        self.assertEqual(self.expected(d), content(0, SIZE))

    def test_full_download(self):
        d = tempfile.mkdtemp()
        ok = Task(self.url, d, n=4, force_new=True).start()
        self.assertTrue(ok)
        self.assertEqual(self.expected(d), content(0, SIZE))
        self.assertFalse(os.path.exists(os.path.join(d, "f.bin.mtdl.json")))
        self.assertFalse(os.path.exists(os.path.join(d, "f.bin.part")))

    def test_sha256_stored_and_matches(self):
        import hashlib
        d = tempfile.mkdtemp()
        t = Task(self.url, d, n=2, force_new=True)
        self.assertTrue(t.start())
        expected = hashlib.sha256(content(0, SIZE)).hexdigest()
        self.assertEqual(t.sha256, expected)

    def test_sha256_expected_pass(self):
        import hashlib
        d = tempfile.mkdtemp()
        good = hashlib.sha256(content(0, SIZE)).hexdigest()
        ok = Task(self.url, d, n=2, force_new=True, sha256_expected=good).start()
        self.assertTrue(ok, "correct expected digest must succeed")
        self.assertTrue(os.path.exists(os.path.join(d, "f.bin")))

    def test_sha256_expected_mismatch(self):
        d = tempfile.mkdtemp()
        bad = "0" * 64
        t = Task(self.url, d, n=2, force_new=True, sha256_expected=bad)
        self.assertFalse(t.start())
        self.assertIn("SHA-256 mismatch", t.error or "")
        # a mismatch must NOT leave a finished file in the destination
        self.assertFalse(os.path.exists(os.path.join(d, "f.bin")))
        # and the partial must be cleaned from the workdir
        self.assertFalse(os.path.exists(mstate.part_path(t.token)))
        self.assertFalse(os.path.exists(mstate.state_path(t.token)))

    def test_parallel_ok_range_server(self):
        """The range-capable server must pass the parallel-connection check."""
        self.assertTrue(net.parallel_ok(self.url, SIZE, 4))

    def test_parallel_ok_false_for_no_range_server(self):
        """A server that ignores Range must fail the parallel check."""
        self.assertFalse(net.parallel_ok(self.url_nor, SIZE, 4))

    def test_no_range_server_falls_back_to_single(self):
        d = tempfile.mkdtemp()
        t = Task(self.url_nor, d, n=4)
        self.assertTrue(t.start())
        self.assertFalse(t.range_ok, "no-range server detected as range-capable")
        self.assertFalse(t.parallel_supported)
        self.assertEqual(t.mode, "single", "must fall back to one connection")
        self.assertEqual(t.connections_used, 1)
        self.assertEqual(self.expected(d), content(0, SIZE))

    def test_range_server_uses_multiple_connections(self):
        d = tempfile.mkdtemp()
        t = Task(self.url, d, n=4, force_new=True)
        self.assertTrue(t.start())
        self.assertTrue(t.range_ok)
        self.assertTrue(t.parallel_supported, "range server should allow parallel")
        self.assertEqual(t.mode, "segments")
        self.assertEqual(t.connections_used, 4)
        # per-connection view should report all four complete
        self.assertEqual(len(t.connections_view()), 4)
        self.assertTrue(all(c["state"] == "done" for c in t.connections_view()))
        self.assertEqual(t.merge_view()["state"], "done")

    def test_pause_resume(self):
        d = tempfile.mkdtemp()
        t = Task(self.url, d, n=2, force_new=True)
        th = threading.Thread(target=t.start, daemon=True)
        th.start()
        deadline = time.time() + 30
        while t.progress_bytes() < SIZE // 4 and time.time() < deadline:
            time.sleep(0.05)
        t.pause()
        # let any in-flight chunk drain (a paused worker stops at the next
        # chunk boundary, mid-read) before sampling stability
        time.sleep(1.0)
        p1 = t.progress_bytes()
        time.sleep(0.5)
        self.assertEqual(p1, t.progress_bytes(), "progress moved while paused")
        self.assertTrue(th.is_alive(), "workers left while paused")
        t.resume()
        th.join(timeout=60)
        self.assertFalse(th.is_alive(), "task did not finish after resume")
        self.assertEqual(self.expected(d), content(0, SIZE))
        self.assertTrue(os.path.exists(os.path.join(d, "f.bin")))

    def test_cancel_cleans_up(self):
        d = tempfile.mkdtemp()
        t = Task(self.url, d, n=2, force_new=True)
        th = threading.Thread(target=t.start, daemon=True)
        th.start()
        deadline = time.time() + 30
        while t.progress_bytes() < SIZE // 8 and time.time() < deadline:
            time.sleep(0.05)
        t.cancel()
        th.join(timeout=10)
        self.assertFalse(th.is_alive())
        self.assertFalse(os.path.exists(os.path.join(d, "f.bin")))
        self.assertFalse(os.path.exists(os.path.join(d, "f.bin.part")))
        self.assertFalse(os.path.exists(os.path.join(d, "f.bin.mtdl.json")))
        # cancel must also wipe the workdir chunks + sidecar
        self.assertFalse(os.path.exists(mstate.part_path(t.token)))
        self.assertFalse(os.path.exists(mstate.state_path(t.token)))

    def test_speed_limit_throttles(self):
        """A 3 MiB/s cap on a fast localhost download must dominate the
        transfer: 16 MiB takes ~5.3 s no matter how fast the server is."""
        d = tempfile.mkdtemp()
        t = Task(self.url, d, n=2, force_new=True, limit_kbps=3 * 1024)
        th = threading.Thread(target=t.start, daemon=True)
        t0 = time.time()
        th.start()
        th.join(timeout=120)
        dur = time.time() - t0
        self.assertFalse(th.is_alive(), "throttled download did not finish")
        self.assertGreaterEqual(
            dur, 5.0, f"speed limit not enforced (finished in {dur:.1f} s)")
        self.assertEqual(self.expected(d), content(0, SIZE))

    def test_cancel_restarts_from_beginning(self):
        """After a cancel, re-adding the URL must start fresh (no resume)."""
        d = tempfile.mkdtemp()
        t1 = Task(self.url, d, n=4, force_new=True)
        th = threading.Thread(target=t1.start, daemon=True)
        th.start()
        deadline = time.time() + 30
        while t1.progress_bytes() < SIZE // 8 and time.time() < deadline:
            time.sleep(0.05)
        t1.cancel()
        th.join(timeout=10)
        # No resumable state may remain for this URL.
        self.assertIsNone(mstate.find_by_url(self.url)[1])

        # A fresh task for the same URL gets a new workdir entry and climbs
        # from 0 — i.e. it does not resume t1's progress.
        t2 = Task(self.url, d, n=4)
        self.assertNotEqual(t2.token, t1.token)
        th2 = threading.Thread(target=t2.start, daemon=True)
        th2.start()
        deadline2 = time.time() + 30
        while t2.progress_bytes() < SIZE // 16 and time.time() < deadline2:
            time.sleep(0.05)
        self.assertGreater(t2.progress_bytes(), 0, "fresh task made no progress")
        t2.cancel()
        th2.join(timeout=10)

    def test_resume_after_restart(self):
        """Simulate a restart: pause persists the sidecar, a fresh Task adopts
        it and continues from the saved offsets."""
        d = tempfile.mkdtemp()
        t1 = Task(self.url, d, n=4)
        th = threading.Thread(target=t1.start, daemon=True)
        th.start()
        deadline = time.time() + 30
        while t1.progress_bytes() < SIZE // 2 and time.time() < deadline:
            time.sleep(0.05)
        off = t1.progress_bytes()
        self.assertGreater(off, SIZE // 4)
        t1.pause()  # persists offsets; thread then idles (stands in for death)

        t2 = Task(self.url, d, n=4)  # "new process": adopts the sidecar
        self.assertTrue(t2.start())
        self.assertEqual(self.expected(d), content(0, SIZE))


    def test_live_progress_within_slice(self):
        """progress_bytes() must climb *inside* a slice, not jump at slice
        boundaries (that made the UI look frozen at 0%)."""
        d = tempfile.mkdtemp()
        t = Task(self.url, d, n=8, force_new=True)
        th = threading.Thread(target=t.start, daemon=True)
        th.start()
        samples = [0]
        deadline = time.time() + 30
        while time.time() < deadline and th.is_alive():
            samples.append(t.progress_bytes())
            time.sleep(0.1)
        if th.is_alive():
            t.cancel()
            th.join(10)
        interior = [p for p in samples if 0 < p < SIZE]
        self.assertTrue(
            interior,
            f"no mid-slice progress observed (samples: {samples[:8]}…)")

    def test_scan_resumable_and_adopt(self):
        """M3 startup path: scan_resumable (workdir) finds the interrupted
        sidecar; Task.adopt resumes it without re-probing."""
        d = tempfile.mkdtemp()
        t1 = Task(self.url, d, n=4)
        th = threading.Thread(target=t1.start, daemon=True)
        th.start()
        deadline = time.time() + 30
        while t1.progress_bytes() < SIZE // 2 and time.time() < deadline:
            time.sleep(0.05)
        t1.pause()

        hits = mstate.scan_resumable()
        self.assertEqual(len(hits), 1)
        path, st = hits[0]
        self.assertEqual(st["final_name"], "f.bin")

        t2 = Task.adopt(path)
        self.assertIsNotNone(t2)
        self.assertEqual(t2.total, SIZE)
        self.assertEqual(t2.save_dir, d)  # destination restored from sidecar
        self.assertTrue(t2.start())
        self.assertEqual(self.expected(d), content(0, SIZE))
        # a finished download leaves nothing for the next scan
        self.assertEqual(mstate.scan_resumable(), [])


if __name__ == "__main__":
    unittest.main()
