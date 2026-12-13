import os
import tempfile
import unittest

from mt.engine import state


class TestNaming(unittest.TestCase):
    def test_name_from_url(self):
        self.assertEqual(state.name_from_url("https://x.com/a/b/file.zip"), "file.zip")
        self.assertEqual(state.name_from_url("https://x.com/"), "download")
        self.assertEqual(state.name_from_url("https://x.com/a/b/it%20is.zip"), "it is.zip")

    def test_unsafe_chars(self):
        self.assertEqual(state.safe_name('a<b>c:"d/\\?.zip'), "a_b_c__d___.zip")
        self.assertEqual(state.safe_name("   "), "download")


class TestSidecar(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_roundtrip(self):
        p = state.state_path(self.dir, "x.zip")
        st = state.new_state("u", "fu", 100, True, "x.zip", 4)
        state.save_state(p, st)
        out = state.load_state(p)
        self.assertEqual(out["final_name"], "x.zip")
        self.assertEqual(out["resume"], [0, 0, 0, 0])
        state.delete_state(p)
        self.assertIsNone(state.load_state(p))

    def test_pick_dedup(self):
        url = "https://x.com/f.zip"
        name, resume = state.pick_final_name(url, self.dir)
        self.assertEqual(name, "f.zip")
        self.assertIsNone(resume)
        with open(os.path.join(self.dir, "f.zip"), "w"):
            pass
        name, _ = state.pick_final_name(url, self.dir)
        self.assertEqual(name, "f (1).zip")
        with open(os.path.join(self.dir, "f (1).zip"), "w"):
            pass
        name, _ = state.pick_final_name(url, self.dir)
        self.assertEqual(name, "f (2).zip")

    def test_pick_resumes_sidecar(self):
        st = state.new_state("https://x.com/f.zip", "https://x.com/f.zip", 100,
                             True, "f.zip", 4)
        state.save_state(state.state_path(self.dir, "f.zip"), st)
        name, resume = state.pick_final_name("https://x.com/f.zip", self.dir)
        self.assertEqual(name, "f.zip")
        self.assertIsNotNone(resume)
        # force_new skips the sidecar; no collision yet, so the name is kept
        # but no resume (and the task will start a fresh part file)
        name, resume = state.pick_final_name("https://x.com/f.zip", self.dir,
                                              force_new=True)
        self.assertEqual(name, "f.zip")
        self.assertIsNone(resume)


class TestScanResumable(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def _sidecar(self, name, with_part=True, with_final=False):
        st = state.new_state("u", "u", 100, True, name, 4)
        state.save_state(state.state_path(self.dir, name), st)
        if with_part:
            open(state.part_path(self.dir, name), "wb").close()
        if with_final:
            open(os.path.join(self.dir, name), "wb").close()

    def test_finds_interrupted(self):
        self._sidecar("a.bin")
        self._sidecar("b.bin", with_part=False)          # no part: skip
        hits = state.scan_resumable(self.dir)
        self.assertEqual([h[1]["final_name"] for h in hits], ["a.bin"])

    def test_prunes_completed_sidecar(self):
        self._sidecar("a.bin", with_final=True)
        self.assertEqual(state.scan_resumable(self.dir), [])
        self.assertIsNone(state.load_state(state.state_path(self.dir, "a.bin")))

    def test_missing_dir(self):
        self.assertEqual(state.scan_resumable(self.dir + "nope"), [])


if __name__ == "__main__":
    unittest.main()
