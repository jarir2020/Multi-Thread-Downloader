"""GUI layout & font-metric regression tests (no clipped text or controls)."""

import os
import tkinter as tk
from tkinter import font, ttk
import unittest
from unittest.mock import patch

from mt.ui.app import App, COL_SAMPLES, HDR


def _has_display():
    if os.name == "nt":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@unittest.skipUnless(_has_display(), "requires a GUI display")
class TestUiLayout(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        with patch("mt.ui.app.scan_resumable", return_value=[]):
            self.app = App(self.root)
        self.item = self.app.tree.insert(
            "",
            "end",
            values=(
                "100MB.zip",
                "100 MB",
                "18.5 MB",
                "18.5%",
                "12.3 MB/s",
                "0:00:07",
                "interrupted",
                "https://example.com/100MB.zip",
            ),
        )
        self.root.update_idletasks()
        self.root.update()

    def tearDown(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def test_row_height_covers_font_linespace(self):
        f_def = font.nametofont("TkDefaultFont")
        f_hdr = font.nametofont("TkHeadingFont")
        linespace = max(f_def.metrics("linespace"), f_hdr.metrics("linespace"))
        style_rh = int(ttk.Style(self.root).configure("Treeview", "rowheight"))
        self.assertGreaterEqual(style_rh, linespace + 6)
        bbox = self.app.tree.bbox(self.item)
        self.assertTrue(bbox, "sample row should be visible")
        self.assertGreaterEqual(bbox[3], linespace)

    def test_columns_cover_headers_and_sample_values(self):
        f_def = font.nametofont("TkDefaultFont")
        f_hdr = font.nametofont("TkHeadingFont")
        for col, sample in COL_SAMPLES.items():
            need = max(f_hdr.measure(HDR[col]), f_def.measure(sample))
            self.assertGreaterEqual(self.app.tree.column(col, "width"), need, col)
            self.assertGreaterEqual(self.app.col_mins[col], need, col)

    def _assert_bars_unclipped(self):
        rw = self.root.winfo_width()
        rh = self.root.winfo_height()
        for w in (self.app._top, self.app._top_btns, self.app._top_stats,
                  self.app._row2, self.app.status):
            self.assertGreaterEqual(w.winfo_height(), w.winfo_reqheight(), str(w))
            self.assertLessEqual(w.winfo_x() + w.winfo_width(), rw + 1, str(w))
            self.assertLessEqual(w.winfo_y() + w.winfo_height(), rh + 1, str(w))
        self.assertLessEqual(
            self.app._top_stats.winfo_x() + self.app._top_stats.winfo_width(),
            self.app._top.winfo_width() + 1,
        )

    def test_no_clipped_bars_at_initial_size(self):
        self.assertFalse(self.app._top_stacked)
        self._assert_bars_unclipped()

    def test_no_clipped_bars_at_minsize_with_long_status(self):
        self.app.status.config(
            text="Found 1 interrupted download(s) — select and Resume to continue, or Cancel to discard."
        )
        mw, mh = self.root.minsize()
        self.root.geometry(f"{mw}x{mh}")
        self.root.update_idletasks()
        self.root.update()
        self._assert_bars_unclipped()
        self.assertGreater(self.app.tree.winfo_height(), self.app._row_h * 2)

    def test_add_dialog_unclipped(self):
        self.app._add_dialog()
        self.root.update_idletasks()
        self.root.update()
        dlg = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)][0]
        add_btn = [w for w in dlg.winfo_children() if isinstance(w, ttk.Button)][0]
        self.assertGreaterEqual(add_btn.winfo_height(), add_btn.winfo_reqheight())
        self.assertLessEqual(add_btn.winfo_y() + add_btn.winfo_height(), dlg.winfo_height() + 1)
        dlg.destroy()


if __name__ == "__main__":
    unittest.main()
