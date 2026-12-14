import json
import os
import tempfile
import unittest
from unittest import mock

from mt.engine import history


class TestHistory(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._p = mock.patch.dict(os.environ, {"MTD_DATA_DIR": self.dir})
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def _rec(self, name, url, total=1, secs=1.0):
        return {"ts": 1.0, "url": url, "name": name,
                "path": "/d/" + name, "total": total, "seconds": secs}

    def test_record_and_load_newest_first(self):
        history.record(self._rec("a", "http://x/a"))
        history.record(self._rec("b", "http://x/b"))
        recs = history.load()
        self.assertEqual([r["name"] for r in recs], ["b", "a"])

    def test_load_missing_file(self):
        self.assertEqual(history.load(), [])

    def test_search_case_insensitive(self):
        history.record(self._rec("alpha.zip", "http://x/a"))
        history.record(self._rec("beta.zip", "http://x/b"))
        self.assertEqual(len(history.search("ALPHA")), 1)
        self.assertEqual(len(history.search("zip")), 2)
        self.assertEqual(len(history.search("x/b")), 1)   # matches url
        self.assertEqual(len(history.search("nope")), 0)

    def test_clear(self):
        history.record(self._rec("a", "http://x/a"))
        history.clear()
        self.assertEqual(history.load(), [])

    def test_drop_by_url(self):
        history.record(self._rec("a", "http://x/a"))
        history.record(self._rec("b", "http://x/b"))
        self.assertEqual(history.drop(["http://x/a"]), 1)
        self.assertEqual([r["name"] for r in history.load()], ["b"])
        self.assertEqual(history.drop(["http://x/none"]), 0)

    def test_persists_across_connections(self):
        history.record(self._rec("a", "http://x/a"))
        # a fresh process would open a fresh connection; simulate that the
        # on-disk file is the source of truth
        self.assertTrue(os.path.exists(history.db_path()))
        self.assertEqual(history.load()[0]["name"], "a")

    def test_migrates_legacy_jsonl(self):
        legacy = history.legacy_path()
        with open(legacy, "w") as f:
            f.write(json.dumps(self._rec("old", "http://x/old")) + "\n")
            f.write(json.dumps(self._rec("older", "http://x/older")) + "\n")
        recs = history.load()          # first access triggers migration
        self.assertEqual(sorted(r["name"] for r in recs),
                         ["old", "older"])
        # legacy file consumed, so it is never double-counted
        history.record(self._rec("old", "http://x/old"))
        self.assertEqual(len([r for r in history.load() if r["name"] == "old"]), 2)
        self.assertFalse(os.path.exists(legacy))


if __name__ == "__main__":
    unittest.main()
