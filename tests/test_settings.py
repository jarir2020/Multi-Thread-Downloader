import os
import tempfile
import unittest
from unittest import mock

from mt.engine import settings


class TestSettings(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self._p = mock.patch.dict(os.environ, {"MTD_DATA_DIR": self.d})
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def test_missing_file_defaults(self):
        self.assertEqual(settings.load(), {})
        self.assertIsNone(settings.get("nope"))

    def test_set_many_and_get(self):
        settings.set_many({"auto_category": True, "bridge_port": 55510})
        self.assertTrue(settings.get("auto_category"))
        self.assertEqual(settings.get("bridge_port"), 55510)

    def test_merge_keeps_other_keys(self):
        settings.set_many({"global_limit_kbps": 512})
        settings.set_many({"category_dirs": {"music": "/m"}})
        d = settings.load()
        self.assertEqual(d.get("global_limit_kbps"), 512)
        self.assertEqual(d.get("category_dirs"), {"music": "/m"})


if __name__ == "__main__":
    unittest.main()
