import unittest

from mt.engine import slices


class TestSlices(unittest.TestCase):
    def check(self, total, n):
        s = slices.compute_slices(total, n)
        slices.validate(s, total)
        return s

    def test_exact_division(self):
        s = self.check(100, 4)
        self.assertEqual(s, [(0, 24), (25, 49), (50, 74), (75, 99)])

    def test_remainder_goes_to_first(self):
        s = self.check(10, 3)
        self.assertEqual(s, [(0, 3), (4, 6), (7, 9)])

    def test_more_slices_than_bytes(self):
        s = self.check(2, 8)
        self.assertEqual(s, [(0, 0), (1, 1)])

    def test_single_slice(self):
        s = self.check(1000, 1)
        self.assertEqual(s, [(0, 999)])

    def test_small_total(self):
        s = self.check(1, 32)
        self.assertEqual(s, [(0, 0)])

    def test_zero_total(self):
        self.assertEqual(slices.compute_slices(0, 8), [])


if __name__ == "__main__":
    unittest.main()
