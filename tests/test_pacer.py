import time
import unittest

from mt.engine.pacer import Pacer


class TestPacer(unittest.TestCase):
    def test_no_limit_no_sleep(self):
        p = Pacer(0)
        t0 = time.time()
        p.account(1 << 20)
        self.assertLess(time.time() - t0, 0.05)

    def test_limit_throttles(self):
        # 5 MiB/s cap: 10 x 1 MiB must cost ~2 s of sleep
        p = Pacer(5 << 20)
        t0 = time.time()
        for _ in range(10):
            p.account(1 << 20)
        elapsed = time.time() - t0
        self.assertGreaterEqual(
            elapsed, 1.5, f"expected >= 1.5 s of throttling, got {elapsed:.2f} s")
        self.assertLess(elapsed, 4.0, f"pacer overslept: {elapsed:.2f} s")

    def test_sleep_matches_allowance(self):
        # Writing 5 MiB against a 10 MiB/s cap costs ~0.5 s — not more,
        # not per-call, just the time allowance for those bytes.
        p = Pacer(10 << 20)
        t0 = time.time()
        for _ in range(5):
            p.account(1 << 20)
        elapsed = time.time() - t0
        self.assertGreaterEqual(elapsed, 0.4, f"throttled too little: {elapsed:.2f} s")
        self.assertLess(elapsed, 1.2, f"throttled too much: {elapsed:.2f} s")


if __name__ == "__main__":
    unittest.main()
