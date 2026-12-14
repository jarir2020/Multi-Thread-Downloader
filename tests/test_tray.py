"""SNI tray service: icon geometry, menu layout, and a live start/stop
against the real session bus (skipped when no bus / no dbus)."""
import os
import unittest

from mt.tray import TrayService, icon_pixmaps, MENU_ITEMS


class TestIcon(unittest.TestCase):
    def test_pixmap_geometry(self):
        for (w, h, n, data) in icon_pixmaps():
            self.assertEqual(n, w * h * 4)
            self.assertEqual(len(data), n)
            alphas = set(data[3::4])
            # fully opaque pixels and fully transparent corners only
            self.assertTrue(alphas <= {0, 255}, alphas)
            self.assertIn(255, alphas, "icon has no opaque pixels")
            self.assertIn(0, alphas, "rounded corners should be transparent")


class TestMenuSpec(unittest.TestCase):
    def test_five_actions(self):
        actions = [a for _id, _l, a in MENU_ITEMS]
        self.assertIn("show", actions)
        self.assertIn("pause_all", actions)
        self.assertIn("resume_all", actions)
        self.assertIn("quit", actions)
        # exactly one separator
        self.assertEqual(sum(1 for a in actions if a is None), 1)


@unittest.skipUnless(TrayService.available(), "needs a session D-Bus")
class TestLiveTray(unittest.TestCase):
    def test_start_and_stop(self):
        import time
        t = TrayService()
        self.assertTrue(t.start(), "tray service did not start")
        self.assertTrue(t._running)
        t.set_tooltip("test tooltip")     # command queue must not block
        t.stop()
        deadline = time.time() + 10
        while t._running and time.time() < deadline:
            time.sleep(0.1)
        self.assertFalse(t._running)


if __name__ == "__main__":
    unittest.main()
