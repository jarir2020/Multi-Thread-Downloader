"""Theme + category-tag behaviour (needs a display, like the other GUI tests)."""
import os
import tkinter as tk
import unittest
from unittest import mock
from unittest.mock import patch

from mt.ui import theme
from mt.ui.app import App
from mt.engine import settings, categories


def _has_display():
    if os.name == "nt":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@unittest.skipUnless(_has_display(), "requires a GUI display")
class TestTheme(unittest.TestCase):
    def setUp(self):
        self.d = tempfile_dir()
        self._p = mock.patch.dict(os.environ, {
            "MTD_DATA_DIR": self.d, "MTD_WORKDIR": self.d})
        self._p.start()
        settings.set_many({"bridge_enabled": False})
        self.root = tk.Tk()
        with patch("mt.ui.app.scan_resumable", return_value=[]):
            self.app = App(self.root)
        self.root.update_idletasks()

    def tearDown(self):
        self._p.stop()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def test_apply_switches_root_background(self):
        self.app._set_theme("dark")
        self.root.update_idletasks()
        self.assertEqual(self.root.cget("bg"), "#1e1e1e")
        self.app._set_theme("light")
        self.root.update_idletasks()
        self.assertEqual(self.root.cget("bg"), "#f0f0f0")
        self.app._set_theme("contrast")
        self.root.update_idletasks()
        self.assertEqual(self.root.cget("bg"), "#000000")

    def test_theme_is_persisted(self):
        self.app._set_theme("dark")
        self.assertEqual(settings.get("theme"), "dark")

    def test_category_rows_are_tagged(self):
        self.app._add_urls(["https://x/v.mp4", "https://x/p.png",
                            "https://x/doc.pdf", "https://x/other.xyz"],
                           self.d, 4)
        tags = [self.app.tree.item(r.item, "tags")[0] for r in self.app.rows]
        self.assertEqual(tags, ["cat_video", "cat_pictures",
                                "cat_documents", "cat_other"])

    def test_category_tag_helper(self):
        self.assertEqual(theme.category_tag("a.mp3"), "cat_music")
        self.assertEqual(
            theme.category_tag("a.pdf"), "cat_" + categories.category_of("a.pdf"))

    def test_icon_column_present_with_glyphs(self):
        import mt.ui.app as A
        self.assertIn("icon", A.COLS)
        self.assertIn("icon", A.COL_MINS)
        d = os.environ.get("MTD_DATA_DIR") or self.d
        self.app._add_urls(["https://x/v.mp4", "https://x/m.mp3",
                             "https://x/doc.pdf"], d, 4)
        glyphs = [self.app.tree.item(r.item, "values")[0] for r in self.app.rows]
        self.assertEqual(glyphs[0], A.GLYPHS["video"])
        self.assertEqual(glyphs[1], A.GLYPHS["music"])
        self.assertEqual(glyphs[2], A.GLYPHS["documents"])


def tempfile_dir():
    import tempfile
    return tempfile.mkdtemp()


if __name__ == "__main__":
    unittest.main()
