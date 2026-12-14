"""Per-URL (host) remembered connection count — the url_conns table.

Headless: only exercises the SQLite layer, no display needed.
"""
import os
import tempfile
import unittest
from unittest import mock

from mt.engine import history


class TestUrlConns(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._env = mock.patch.dict(
            os.environ, {"MTD_DATA_DIR": self.dir})
        self._env.start()

    def tearDown(self):
        self._env.stop()

    def test_recall_unknown_is_none(self):
        self.assertIsNone(history.url_conns_recall(
            "https://example.com/file.mp4"))

    def test_remember_recall_roundtrip(self):
        history.url_conns_remember("https://example.com/a.mp4", 12)
        self.assertEqual(
            history.url_conns_recall("https://example.com/a.mp4"), 12)

    def test_same_host_shares_memory(self):
        history.url_conns_remember("https://example.com/one.mp4", 4)
        # a different path on the same host recalls the same value
        self.assertEqual(
            history.url_conns_recall("https://example.com/two.mp4"), 4)

    def test_different_host_is_independent(self):
        history.url_conns_remember("https://a.example.com/x.mp4", 4)
        self.assertIsNone(history.url_conns_recall(
            "https://b.example.com/x.mp4"))

    def test_last_write_wins(self):
        history.url_conns_remember("https://example.com/x.mp4", 4)
        history.url_conns_remember("https://example.com/x.mp4", 16)
        self.assertEqual(
            history.url_conns_recall("https://example.com/x.mp4"), 16)

    def test_scheme_is_part_of_key(self):
        history.url_conns_remember("http://example.com/x", 2)
        # https://example.com is a different host key
        self.assertIsNone(history.url_conns_recall(
            "https://example.com/x"))

    def test_port_is_part_of_key(self):
        history.url_conns_remember("https://example.com:8443/x", 2)
        self.assertIsNone(history.url_conns_recall(
            "https://example.com/x"))

    def test_clear_wipes_all(self):
        history.url_conns_remember("https://example.com/x", 8)
        history.url_conns_remember("https://other.com/y", 4)
        history.url_conns_clear()
        self.assertIsNone(
            history.url_conns_recall("https://example.com/x"))
        self.assertIsNone(
            history.url_conns_recall("https://other.com/y"))

    def test_remember_never_raises_on_bad_input(self):
        # must not throw — these are fire-and-forget writes
        history.url_conns_remember(None, 8)
        history.url_conns_remember("no-scheme", 8)
        history.url_conns_remember("https://example.com/x", "not-a-number")
        history.url_conns_remember("https://example.com/x", 0)
        # none of the above should have created a usable memory
        self.assertIsNone(history.url_conns_recall(
            "https://example.com/x"))
        self.assertIsNone(history.url_conns_recall("no-scheme"))


if __name__ == "__main__":
    unittest.main()
