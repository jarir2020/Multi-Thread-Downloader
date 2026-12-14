"""Stream-capture jobs: the extension feeds chunks to the MTD bridge and the
streamer assembles a finished file. Tests drive the StreamStore directly (the
same object the bridge's /stream/* endpoints call into)."""

import os
import tempfile
import unittest
from unittest import mock

from mt.engine import streamer
from mt.engine import history


class TestStreamer(unittest.TestCase):
    def setUp(self):
        self._wd = tempfile.mkdtemp()
        self._dd = tempfile.mkdtemp()
        self._p = mock.patch.dict(
            os.environ, {"MTD_WORKDIR": self._wd, "MTD_DATA_DIR": self._dd})
        self._p.start()
        self._q = None

    def tearDown(self):
        self._p.stop()

    def _jobs(self):
        return streamer.store()

    # --------------------------------------------------------------- mse

    def test_mse_capture_roundtrip(self):
        save = tempfile.mkdtemp()
        s = self._jobs()
        s.start("m1", "clip", "mse", save_dir=save)
        self.assertTrue(s.chunk("m1", 0, b"aaaa"))
        self.assertTrue(s.chunk("m1", 1, b"bbbb"))
        self.assertTrue(s.chunk("m1", 2, b"cccc"))
        final = s.end("m1", ".m4s")
        self.assertIsNotNone(final, "a raw capture must finalize")
        with open(final, "rb") as f:
            self.assertEqual(f.read(), b"aaaabbbbcccc")
        # the finished capture is recorded in the download history
        self.assertIn("clip", [r["name"] for r in history.load()])

    def test_chunk_unknown_or_paused_job_dropped(self):
        s = self._jobs()
        self.assertFalse(s.chunk("nope", 0, b"x"))          # no such job
        save = tempfile.mkdtemp()
        t = s.start("m2", "x", "mse", save_dir=save)
        t.pause()
        self.assertFalse(s.chunk("m2", 0, b"x"))             # paused
        s.cancel("m2")
        self.assertFalse(s.chunk("m2", 0, b"x"))           # finished/gc'd

    # --------------------------------------------------------------- hls

    def test_hls_capture_finalizes(self):
        save = tempfile.mkdtemp()
        s = self._jobs()
        s.start("h1", "ep", "hls", save_dir=save)
        s.playlist("h1", "#EXTM3U\n#EXTINF:1.0,\na.ts\n#EXTINF:1.0,\nb.ts\n")
        self.assertTrue(s.chunk("h1", 0, b"SEG-A"))
        self.assertTrue(s.chunk("h1", 1, b"SEG-B"))
        final = s.end("h1", "mp4")
        self.assertIsNotNone(final, "an hls capture must finalize")
        # with ffmpeg we get a muxed .mp4; without it we keep the segments
        self.assertTrue(
            final.endswith(".mp4") or final.endswith(".m3u8-dir"),
            f"unexpected final path: {final}")

    def test_cancel_prunes_the_job_dir(self):
        save = tempfile.mkdtemp()
        s = self._jobs()
        s.start("h2", "y", "hls", save_dir=save)
        s.chunk("h2", 0, b"zz")
        s.cancel("h2")
        job_dir = os.path.join(self._wd, "streams", "h2")
        self.assertFalse(os.path.exists(job_dir), "canceled job must be pruned")


if __name__ == "__main__":
    unittest.main()
