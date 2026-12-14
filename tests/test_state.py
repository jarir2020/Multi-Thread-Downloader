import os
import tempfile
import unittest
from unittest import mock

from mt.engine import state


class _WorkdirCase(unittest.TestCase):
    """Isolates each case in its own MTD_WORKDIR + destination dir."""

    def setUp(self):
        self.wd = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        self._p = mock.patch.dict(os.environ, {"MTD_WORKDIR": self.wd})
        self._p.start()

    def tearDown(self):
        self._p.stop()


class TestNaming(unittest.TestCase):
    def test_name_from_url(self):
        self.assertEqual(state.name_from_url("https://x.com/a/b/file.zip"), "file.zip")
        self.assertEqual(state.name_from_url("https://x.com/"), "download")
        self.assertEqual(state.name_from_url("https://x.com/a/b/it%20is.zip"), "it is.zip")

    def test_unsafe_chars(self):
        self.assertEqual(state.safe_name('a<b>c:"d/\\?.zip'), "a_b_c__d___.zip")
        self.assertEqual(state.safe_name("   "), "download")


class TestSidecar(_WorkdirCase):
    def test_roundtrip(self):
        st = state.new_state("u", "fu", 100, True, "x.zip", 4, "segments",
                             "tok1", self.dir)
        p = state.state_path("tok1")
        state.save_state(p, st)
        out = state.load_state(p)
        self.assertEqual(out["token"], "tok1")
        self.assertEqual(out["resume"], [0, 0, 0, 0])
        self.assertEqual(out["save_dir"], self.dir)
        self.assertTrue(os.path.isfile(p))
        self.assertEqual(os.path.dirname(p), self.wd)  # lives in workdir
        state.delete_state(p)
        self.assertIsNone(state.load_state(p))

    def test_pick_dedup(self):
        url = "https://x.com/f.zip"
        self.assertEqual(state.pick_final_name(url, self.dir), "f.zip")
        open(os.path.join(self.dir, "f.zip"), "w").close()
        self.assertEqual(state.pick_final_name(url, self.dir), "f (1).zip")
        open(os.path.join(self.dir, "f (1).zip"), "w").close()
        self.assertEqual(state.pick_final_name(url, self.dir), "f (2).zip")

    def test_pick_preferred_name(self):
        url = "https://x.com/dl?id=9"
        # a browser-supplied filename is used instead of the URL-derived one
        self.assertEqual(state.pick_final_name(url, self.dir, preferred="a.pdf"),
                         "a.pdf")
        open(os.path.join(self.dir, "a.pdf"), "w").close()
        self.assertEqual(state.pick_final_name(url, self.dir, preferred="a.pdf"),
                         "a (1).pdf")

    def test_find_by_url(self):
        st = state.new_state("https://x.com/f.zip", "https://x.com/f.zip", 100,
                             True, "f.zip", 4, "segments", "tok2", self.dir)
        state.save_state(state.state_path("tok2"), st)
        open(state.part_path("tok2"), "wb").close()
        path, found = state.find_by_url("https://x.com/f.zip")
        self.assertIsNotNone(found)
        self.assertEqual(found["token"], "tok2")
        self.assertIsNone(state.find_by_url("https://x.com/other.zip")[1])


class _MkMixin:
    def _mk(self, name, token, save_dir, with_part=True, with_final=False):
        st = state.new_state("u", "u", 100, True, name, 4, "segments",
                             token, save_dir)
        state.save_state(state.state_path(token), st)
        if with_part:
            open(state.part_path(token), "wb").close()
        if with_final:
            os.makedirs(save_dir, exist_ok=True)
            open(os.path.join(save_dir, name), "wb").close()


class TestScanResumable(_WorkdirCase, _MkMixin):
    def test_finds_interrupted(self):
        self._mk("a.bin", "t1", self.dir)
        self._mk("b.bin", "t2", self.dir, with_part=False)  # no part: pruned
        hits = state.scan_resumable()
        self.assertEqual([h[1]["final_name"] for h in hits], ["a.bin"])

    def test_prunes_completed(self):
        self._mk("a.bin", "t1", self.dir, with_final=True)
        self.assertEqual(state.scan_resumable(), [])
        self.assertFalse(os.path.exists(state.state_path("t1")))
        self.assertFalse(os.path.exists(state.part_path("t1")))

    def test_missing_workdir(self):
        with mock.patch.dict(os.environ, {"MTD_WORKDIR": self.dir + "nope"}):
            self.assertEqual(state.scan_resumable(), [])


if __name__ == "__main__":
    unittest.main()
