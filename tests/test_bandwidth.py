import os
import tempfile
import unittest
from unittest import mock

from mt.engine import bandwidth


class TestBandwidth(unittest.TestCase):
    def tearDown(self):
        # never leak a global cap into other tests
        bandwidth.set_global_limit_kbps(0, persist=False)

    def test_zero_limit_no_wait(self):
        bandwidth.set_global_limit_kbps(0, persist=False)
        self.assertEqual(bandwidth.throttle(1 << 20), 0.0)

    def test_throttle_returns_wait_when_over_cap(self):
        # 5 MiB/s cap: pushing 10 MiB must want ~2 s of sleep
        bandwidth.set_global_limit_kbps(5 * 1024, persist=False)
        self.assertGreaterEqual(bandwidth.throttle(10 << 20), 1.5)

    def test_persist_roundtrip(self):
        d = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"MTD_DATA_DIR": d}):
            bandwidth.set_global_limit_kbps(1234, persist=True)
            self.assertEqual(bandwidth.load_persisted(), 1234)
            bandwidth.set_global_limit_kbps(0, persist=True)
            self.assertEqual(bandwidth.load_persisted(), 0)

    def test_load_missing_file(self):
        d = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"MTD_DATA_DIR": d}):
            self.assertEqual(bandwidth.load_persisted(), 0)


if __name__ == "__main__":
    unittest.main()
