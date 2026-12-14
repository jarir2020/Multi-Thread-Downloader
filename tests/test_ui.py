"""GUI layout & font-metric regression tests (no clipped text or controls)."""
import os
import tempfile
import tkinter as tk
from tkinter import font, ttk
import unittest
from unittest import mock
from unittest.mock import patch

from mt.ui.app import App, COL_SAMPLES, HDR, DEFAULT_CONNS
from mt.engine import Task, history, settings, categories


def _has_display():
    if os.name == "nt":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@unittest.skipUnless(_has_display(), "requires a GUI display")
class _AppBase(unittest.TestCase):
    """An App with an isolated data/work dir and no startup scan."""

    settings_extra = {}

    def setUp(self):
        import tempfile
        self.data_dir = tempfile.mkdtemp()
        self._env = mock.patch.dict(
            os.environ, {"MTD_DATA_DIR": self.data_dir,
                         "MTD_WORKDIR": tempfile.mkdtemp()})
        self._env.start()
        settings.set_many({"bridge_enabled": False, **self.settings_extra})
        self.root = tk.Tk()
        with patch("mt.ui.app.scan_resumable", return_value=[]):
            self.app = App(self.root)
        self.root.update_idletasks()

    def tearDown(self):
        self.app._stop_bridge()
        self._env.stop()
        try:
            self.root.destroy()
        except tk.TclError:
            pass


@unittest.skipUnless(_has_display(), "requires a GUI display")
class TestUiLayout(_AppBase):
    def setUp(self):
        super().setUp()
        self.item = self.app.tree.insert(
            "",
            "end",
            values=(
                "🎬",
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


@unittest.skipUnless(_has_display(), "requires a GUI display")
class TestBulkDelete(_AppBase):
    def test_delete_rows_files_history(self):
        import tempfile
        import time
        dest = tempfile.mkdtemp()
        url = "http://example.com/thing.bin"
        t = Task(url, dest)
        t.final_name = "thing.bin"
        with open(os.path.join(dest, "thing.bin"), "wb") as f:
            f.write(b"x" * 100)
        history.record({"ts": time.time(), "url": url, "name": "thing.bin",
                        "path": os.path.join(dest, "thing.bin"),
                        "total": 100, "seconds": 1})
        r = self.app._add_row(url, t, "done")
        self.assertIn(url, [x.url for x in self.app.rows])

        self.app._delete_selected([r], delete_files=True, delete_history=True)

        self.assertNotIn(url, [x.url for x in self.app.rows])
        self.assertFalse(os.path.exists(os.path.join(dest, "thing.bin")))
        self.assertEqual(history.search(url), [])

    def test_delete_without_files_keeps_file(self):
        import tempfile
        dest = tempfile.mkdtemp()
        url = "http://example.com/keep.bin"
        t = Task(url, dest)
        t.final_name = "keep.bin"
        with open(os.path.join(dest, "keep.bin"), "wb") as f:
            f.write(b"x")
        r = self.app._add_row(url, t, "done")
        self.app._delete_selected([r], delete_files=False, delete_history=False)
        self.assertTrue(os.path.exists(os.path.join(dest, "keep.bin")))


@unittest.skipUnless(_has_display(), "requires a GUI display")
class TestCategoryRouting(_AppBase):
    def test_auto_category_routes_by_extension(self):
        import tempfile
        docs = tempfile.mkdtemp()
        settings.set_many({"category_dirs": {categories.DOCUMENTS: docs},
                           "auto_category": True})
        self.app._add_urls(["https://x/a.pdf"], "/unused", 8, 0,
                           auto_category=True)
        self.assertEqual(self.app.rows[-1].task.save_dir, docs)

    def test_no_auto_category_uses_given_dir(self):
        out = tempfile.mkdtemp()
        self.app._add_urls(["https://x/a.pdf"], out, 8, 0, auto_category=False)
        self.assertEqual(self.app.rows[-1].task.save_dir, out)


@unittest.skipUnless(_has_display(), "requires a GUI display")
class TestBridge(_AppBase):
    settings_extra = {"bridge_enabled": True, "bridge_port": 0}

    def test_bridge_post_adds_row(self):
        import json
        import urllib.request
        import time
        self.assertIsNotNone(self.app.bridge, "bridge should be running")
        port = self.app.bridge.port
        url = "http://127.0.0.1:1/bridge-test.bin"  # unroutable on purpose:
        # the row will fail its probe — we only assert it was created
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/download",
            data=json.dumps({"url": url, "connections": 4}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            out = json.loads(r.read())
        self.assertTrue(out["ok"])
        deadline = time.time() + 10
        while time.time() < deadline:
            self.root.update()          # run the bridge's scheduled Tk work
            if any(x.url == url for x in self.app.rows):
                break
            time.sleep(0.1)
        self.assertTrue(any(x.url == url for x in self.app.rows),
                         "bridge did not add a row")


@unittest.skipUnless(_has_display(), "requires a GUI display")
class TestRememberedConns(_AppBase):
    """_add_urls consults the per-host remembered connection count."""

    def _fake_task(self, fake_cls):
        fake = fake_cls.return_value
        fake.total = 0
        fake.final_name = None
        fake.progress_bytes = lambda: 0
        return fake

    def test_remembered_value_beats_default(self):
        url = "https://example.com/a.bin"
        history.url_conns_remember(url, 12)
        with patch("mt.ui.app.Task") as fake_cls:
            self._fake_task(fake_cls)
            added, resumed, skipped, remembered = \
                self.app._add_urls([url], self.data_dir, n=DEFAULT_CONNS)
        self.assertEqual((added, resumed, skipped, remembered),
                          (1, 0, 0, 1))
        self.assertEqual(fake_cls.call_args.kwargs["n"], 12)

    def test_explicit_n_beats_remembered(self):
        url = "https://example.com/b.bin"
        history.url_conns_remember(url, 12)
        with patch("mt.ui.app.Task") as fake_cls:
            self._fake_task(fake_cls)
            added, resumed, skipped, remembered = \
                self.app._add_urls([url], self.data_dir, n=4)
        self.assertEqual(remembered, 0)
        self.assertEqual(fake_cls.call_args.kwargs["n"], 4)
        # the explicit choice is re-remembered (last write wins)
        self.assertEqual(history.url_conns_recall(url), 4)

    def test_no_memory_keeps_default(self):
        url = "https://example.com/c.bin"
        with patch("mt.ui.app.Task") as fake_cls:
            self._fake_task(fake_cls)
            added, resumed, skipped, remembered = \
                self.app._add_urls([url], self.data_dir, n=DEFAULT_CONNS)
        self.assertEqual((added, remembered), (1, 0))
        self.assertEqual(fake_cls.call_args.kwargs["n"], DEFAULT_CONNS)

    def test_ftp_never_uses_memory(self):
        url = "ftp://ftp.example.com/d.bin"
        with patch("mt.ui.app.grabber.FtpTask") as fake_ftp:
            self._fake_task(fake_ftp)
            added, resumed, skipped, remembered = \
                self.app._add_urls([url], self.data_dir, n=DEFAULT_CONNS)
        self.assertEqual((added, remembered), (1, 0))
        self.assertNotIn("n", fake_ftp.call_args.kwargs)
        self.assertIsNone(history.url_conns_recall(url))

    def test_done_remembers_connections_used(self):
        url = "https://example.com/e.bin"
        with patch("mt.ui.app.Task") as fake_cls:
            task = self._fake_task(fake_cls)
            self.app._add_urls([url], self.data_dir, n=DEFAULT_CONNS)
            task.url = url
            task.mode = "segments"
            task.connections_used = 10
            self.app._on_event(
                "done", task, {"path": "/tmp/e.bin", "total": 100,
                               "seconds": 1.0})
        self.assertEqual(history.url_conns_recall(url), 10)

    def test_stream_mode_does_not_remember(self):
        url = "https://example.com/f.bin"
        with patch("mt.ui.app.Task") as fake_cls:
            task = self._fake_task(fake_cls)
            self.app._add_urls([url], self.data_dir, n=DEFAULT_CONNS)
            task.url = url
            task.mode = "stream"
            task.connections_used = 99
            self.app._on_event(
                "done", task, {"path": "/tmp/f.bin", "total": 100,
                               "seconds": 1.0})
        # only the enqueue-time remember (default 8) should exist
        self.assertEqual(history.url_conns_recall(url), DEFAULT_CONNS)


if __name__ == "__main__":
    unittest.main()
