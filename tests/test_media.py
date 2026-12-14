import os
import queue
import stat
import tempfile
import threading
import time
import unittest
from unittest import mock

from mt.engine import media

MEDIA_URL = "https://www.youtube.com/watch?v=fake123"


def _fake_ytdlp(dir):
    """A fake yt-dlp: --simulate prints title/ext; download mode streams
    progress lines, honours a .part resume, and writes the final file."""
    p = os.path.join(dir, "fake-ytdlp")
    with open(p, "w") as f:
        f.write("""#!/bin/bash
if [[ "$1" == "--simulate" ]]; then
  echo "Fake Title"
  echo "mp4"
  exit 0
fi
OUT=""
while [[ $# -gt 0 ]]; do
  [[ "$1" == "-o" ]] && OUT="$2" && shift
  shift
done
OUT="${OUT//%(ext)s/mp4}"
PART="${OUT}.part"
P0=0
[[ -f "$PART" ]] && P0=50
for p in $(seq $((P0 + 25)) 25 100); do
  echo "[download] ${p}.0% of 100.00MiB at 5.00MiB/s eta 0:01"
  echo "$p" > "$PART"
  sleep 0.2
done
rm -f "$PART"
echo "fakedata" > "$OUT"
echo "[download] 100.0% of 100.00MiB"
exit 0
""")
    os.chmod(p, 0o755)
    return p


class TestMediaUrl(unittest.TestCase):
    def test_recognised_hosts(self):
        self.assertTrue(media.is_media_url("https://www.youtube.com/watch?v=x"))
        self.assertTrue(media.is_media_url("https://youtu.be/abc"))
        self.assertTrue(media.is_media_url("https://music.youtube.com/x"))
        self.assertTrue(media.is_media_url("https://www.tiktok.com/@x/video/1"))
        self.assertFalse(media.is_media_url("https://example.com/file.zip"))
        self.assertFalse(media.is_media_url("not a url"))


class TestParseProgress(unittest.TestCase):
    def test_estimate_total(self):
        p = media.parse_progress(
            "[download] 43.2% of ~ 50.00MiB at 2.00MiB/s eta 00:04")
        self.assertIsNotNone(p)
        self.assertAlmostEqual(p["pct"], 43.2)
        self.assertIsNone(p["total"])      # "~" = estimate
        self.assertAlmostEqual(p["speed"], 2 * 1024 ** 2)

    def test_exact_total(self):
        p = media.parse_progress("[download] 100.0% of 100.00MiB")
        self.assertEqual(p["total"], 100 * 1024 ** 2)

    def test_non_progress_line(self):
        self.assertIsNone(media.parse_progress("[info] extracting URL"))


class TestMediaTask(unittest.TestCase):
    def setUp(self):
        self.wd = tempfile.mkdtemp()
        self.fake = _fake_ytdlp(self.wd)
        self._p = mock.patch.dict(os.environ, {
            "MTD_WORKDIR": self.wd, "MTD_YTDLP": self.fake})
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def _drain(self, q):
        out = []
        while True:
            try:
                out.append(q.get_nowait())
            except queue.Empty:
                return out

    def test_full_download_moves_result(self):
        d = tempfile.mkdtemp()
        q = queue.Queue()
        t = media.MediaTask(MEDIA_URL, d, q=q)
        self.assertTrue(t.start())
        events = [e[0] for e in self._drain(q)]
        self.assertIn("start", events)
        self.assertIn("progress", events)
        self.assertIn("done", events)
        final = os.path.join(d, "Fake Title.mp4")
        self.assertTrue(os.path.exists(final))
        self.assertEqual(t.final_name, "Fake Title.mp4")
        self.assertEqual(t.merge_view()["state"], "done")

    def test_resume_after_pause(self):
        d = tempfile.mkdtemp()
        q = queue.Queue()
        t = media.MediaTask(MEDIA_URL, d, q=q)
        th = threading.Thread(target=t.start, daemon=True)
        th.start()
        time.sleep(0.4)
        t.pause()
        time.sleep(0.3)
        self.assertTrue(th.is_alive(), "should be blocked while paused")
        t.resume()
        th.join(timeout=30)
        self.assertFalse(th.is_alive())
        self.assertTrue(os.path.exists(os.path.join(d, "Fake Title.mp4")))

    def test_cancel_cleans_workdir(self):
        d = tempfile.mkdtemp()
        q = queue.Queue()
        t = media.MediaTask(MEDIA_URL, d, q=q)
        th = threading.Thread(target=t.start, daemon=True)
        th.start()
        time.sleep(0.3)
        t.cancel()
        th.join(timeout=10)
        self.assertFalse(th.is_alive())
        self.assertFalse(any(n.startswith(t.token + ".")
                              for n in os.listdir(self.wd)))
        self.assertFalse(os.path.exists(os.path.join(d, "Fake Title.mp4")))
        events = self._drain(q)
        self.assertIn("failed", [e[0] for e in events])

    def test_missing_ytdlp_reports_error(self):
        d = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"MTD_YTDLP": "/nonexistent"}):
            q = queue.Queue()
            t = media.MediaTask(MEDIA_URL, d, q=q)
            self.assertFalse(t.start())
            self.assertTrue("yt-dlp" in (t.error or ""))
            self.assertIn("failed", [e[0] for e in self._drain(q)])


if __name__ == "__main__":
    unittest.main()
