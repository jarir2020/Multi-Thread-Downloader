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


if __name__ == "__main__":
    unittest.main()
