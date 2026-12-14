"""Tkinter GUI: download table, add-URL dialog, pause/resume/cancel, queue."""

import os
import queue
import threading
import time
import tkinter as tk
from collections import deque
from tkinter import filedialog, font, ttk

from ..bridge import Bridge, DEFAULT_PORT
from ..engine import Task, history, settings, categories, grabber, streamer
from ..engine import bandwidth
from ..engine import state as mstate
from ..engine import media
from ..engine.state import find_by_url, name_from_url, scan_resumable
import mt
from .. import changelog, i18n
from . import theme as theme_mod

MAX_ACTIVE = 3
HIST = 3.0  # seconds of history kept for speed/ETA
POLL_MS = 250

COLS = ("icon", "name", "size", "done", "pct", "speed", "eta", "status")
HDR = {"icon": "", "name": "Name", "size": "Size", "done": "Done",
       "pct": "%", "speed": "Speed", "eta": "ETA", "status": "Status",
       "url": "URL"}
# Columns are always fitted to the window width (Tk Treeview otherwise
# squishes every column proportionally and clips the header text).
COL_WEIGHTS = {"icon": 0, "name": 20, "size": 7, "done": 7, "pct": 5,
               "speed": 8, "eta": 7, "status": 11, "url": 25}
COL_MINS = {"icon": 30, "name": 80, "size": 60, "done": 60, "pct": 50,
            "speed": 64, "eta": 56, "status": 90, "url": 120}
COL_SAMPLES = {"name": "100MB.zip", "size": "100 MB", "done": "18.5 MB",
               "pct": "100.0%", "speed": "99.9 MB/s", "eta": "0:00:00",
               "status": "interrupted", "url": "https://example.com/file.zip"}
# Per-file-type icon glyphs (rendered in the narrow leading column).
GLYPHS = {"documents": "📄", "music": "🎵", "video": "🎬",
          "pictures": "🖼", "other": "⬇"}
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), "Downloads")
DEFAULT_CONNS = 8  # dialog default; a remembered per-host value beats it


def _glyph(name):
    """Icon glyph for a filename, by category (falls back to the generic one)."""
    from ..engine import categories
    return GLYPHS.get(categories.category_of(name), GLYPHS["other"])


def _human(n):
    """Compact human size: '100 MB', '19.5 MB', '768 KB', '512 B'."""
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            s = f"{n:.1f}"
            if s.endswith(".0"):
                s = s[:-2]          # 100.0 -> 100, 5.0 -> 5
            return f"{s} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


def _dur(s):
    s = int(s)
    return f"{s // 3600:d}:{s % 3600 // 60:02d}:{s % 60:02d}"


class Row:
    __slots__ = ("task", "thread", "item", "hist", "status", "url")

    def __init__(self, url):
        self.url = url
        self.task = None
        self.thread = None
        self.item = None
        self.hist = deque()
        self.status = "queued"

    @property
    def name(self):
        if self.task and self.task.final_name:
            return self.task.final_name
        return self.url.rsplit("/", 1)[-1] or self.url

    def speed(self):
        if len(self.hist) < 2:
            return 0.0
        (t0, b0), (t1, b1) = self.hist[0], self.hist[-1]
        dt = t1 - t0
        return max(0.0, (b1 - b0) / dt) if dt > 0 else 0.0


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.rows: list[Row] = []
        self._top_stacked = None
        self._last_status_w = 0
        self._hsb_visible = False
        self.tray = None                      # set by main() when available
        self._tray_tip_last = None
        self.theme_name = settings.get("theme", "light")
        self._theme_var = tk.StringVar(value=self.theme_name)

        root.title("Multi-Thread Downloader")
        # Apply the persisted global bandwidth cap before any download starts.
        bandwidth.set_global_limit_kbps(bandwidth.load_persisted(), persist=False)
        from ..engine import net as _net
        _net.set_proxy(settings.get("proxy"))
        self.bridge = None
        self._bridge_q = queue.Queue()
        self._stream_q = queue.Queue()
        theme_mod.apply(self.theme_name, self.root)   # pick the ttk theme first
        self._configure_metrics()
        self._build_ui()
        self._apply_geometry()
        self._scan_resumable()
        self._start_bridge()
        self._apply_theme()
        root.after(POLL_MS, self._poll)

        def _on_close():
            if settings.get("close_to_tray") and self.tray is not None:
                self.root.withdraw()          # keep running; tray still alive
            else:
                self.quit()

        root.protocol("WM_DELETE_WINDOW", _on_close)

    def _apply_theme(self):
        theme_mod.apply(self.theme_name, self.root, self.tree)
        self._configure_metrics()          # re-derive row height under the theme
        for r in self.rows:
            self._retag_row(r)

    def _retag_row(self, r):
        tag = theme_mod.category_tag(r.name)
        try:
            self.tree.item(r.item, tags=(tag,))
        except (tk.TclError, ValueError):
            pass

    def _set_theme(self, name):
        self.theme_name = name
        self._theme_var.set(name)
        settings.set_many({"theme": name})
        self._apply_theme()

    def quit(self):
        self._stop_bridge()
        if self.tray is not None:
            self.tray.stop()
        self.root.destroy()

    def _tray_action(self, action):
        """Tray events arrive on the D-Bus thread; run them here on the Tk
        thread (drained from tray.event_queue in _poll)."""
        if action == "show":
            if self.root.state() == "withdrawn":
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
            else:
                self.root.withdraw()
        elif action == "pause_all":
            self._pause_all()
        elif action == "resume_all":
            self._resume_all()
        elif action == "quit":
            self.quit()

    def _tray_tooltip(self):
        if self.tray is None:
            return
        tip = f"{self._n_active()} active · {self.lbl_speed.cget('text')}"
        if tip != self._tray_tip_last:
            self._tray_tip_last = tip
            self.tray.set_tooltip(tip)

    # ---------- browser bridge ----------

    def _start_bridge(self):
        enabled = bool(settings.get("bridge_enabled", True))
        port = int(settings.get("bridge_port", DEFAULT_PORT))
        if not enabled:
            return
        b = Bridge(self._on_bridge_download, port,
                   on_stream=self._on_bridge_stream)
        try:
            b.start()
        except OSError:
            b.stop()
            return
        self.bridge = b
        self.lbl_bridge.config(text=f"Bridge: port {b.port}")

    def _stop_bridge(self):
        if self.bridge:
            self.bridge.stop()
            self.bridge = None

    def _on_bridge_download(self, payload):
        """Called on the bridge's thread — must NOT touch Tk. Enqueue the
        request; the main-thread poll loop drains it and adds the row."""
        self._bridge_q.put({
            "url": payload["url"],
            "save_dir": payload.get("save_dir") or DEFAULT_DIR,
            "connections": int(payload.get("connections") or 8),
            "limit_kbps": int(payload.get("limit_kbps") or 0),
            "name_hint": payload.get("filename"),
        })
        return {"accepted": True}

    def _on_bridge_stream(self, payload):
        """Stream-capture request from the extension (bridge thread).
        Enqueued; the poll loop applies it on the Tk main thread."""
        self._stream_q.put(payload)
        return {"accepted": True}

    def _stream_op(self, p):
        """Apply one /stream/<op> payload on the main thread. The GUI row is
        created here (the stream task has no worker thread of its own)."""
        op = p.get("op")
        sstore = streamer.store()
        if op == "start":
            task = sstore.start(p["id"], p.get("name") or p["id"],
                                p.get("kind", "mse"), p.get("save_dir"),
                                q=self.q, seg_ext=p.get("seg_ext"))
            r = Row(task.url)
            r.task = task
            ic = _glyph(task.name)
            r.item = self.tree.insert("", "end",
                                      values=(ic, task.name, "—", "0 B", "?",
                                              "—", "—", "streaming", task.url))
            r.status = "streaming"
            self.rows.append(r)
            self._retag_row(r)
            self.status.config(text=f"Capturing stream: {task.name} "
                                    f"(browser playback keeps running)")
        elif op == "chunk":
            sstore.chunk(p["id"], p.get("seq", 0), p.get("data", b""))
        elif op == "playlist":
            sstore.playlist(p["id"], p.get("text", ""))
        elif op == "end":
            sstore.end(p["id"], p.get("ext"))

    # ---------- UI ----------

    def _configure_metrics(self):
        """Derive Treeview row height and minimum column widths from live font metrics
        so HiDPI/large system fonts never clip rows, headers, or cell values."""
        f_def = font.nametofont("TkDefaultFont")
        f_hdr = font.nametofont("TkHeadingFont")
        line_h = max(f_def.metrics("linespace"), f_hdr.metrics("linespace"), 16)
        self._row_h = line_h + max(8, line_h // 4)
        pad_h = max(14, line_h // 2)
        self.col_mins = {
            c: max(
                COL_MINS[c],
                f_hdr.measure(HDR.get(c, "")) + pad_h,
                f_def.measure(COL_SAMPLES.get(c, "")) + pad_h,
            )
            for c in COL_WEIGHTS
        }
        style = ttk.Style(self.root)
        style.configure("Treeview", rowheight=self._row_h)
        style.configure(
            "Treeview.Heading",
            padding=(max(6, line_h // 6), max(4, line_h // 8)),
        )

    def _build_ui(self):
        self._top = ttk.Frame(self.root, padding=8)
        self._top.pack(side="top", fill="x")
        self._top.columnconfigure(1, weight=1)

        self._top_btns = ttk.Frame(self._top)
        ttk.Button(self._top_btns, text=f"＋ {i18n.tr('Add URLs')}…",
                   command=self._add_dialog).pack(side="left")
        ttk.Button(self._top_btns, text=i18n.tr("Pause All"),
                   command=self._pause_all).pack(side="left", padx=(8, 0))
        ttk.Button(self._top_btns, text=i18n.tr("Resume All"),
                   command=self._resume_all).pack(side="left", padx=(8, 0))
        ttk.Button(self._top_btns, text=f"{i18n.tr('History')}…",
                   command=self._history_window).pack(side="left", padx=(8, 0))
        ttk.Button(self._top_btns, text=f"{i18n.tr('Settings')}…",
                   command=self._settings_dialog).pack(side="left", padx=(8, 0))
        ttk.Button(self._top_btns, text=f"{i18n.tr('Changelog')}…",
                   command=self._changelog_window).pack(side="left", padx=(8, 0))
        ttk.Button(self._top_btns, text=f"{i18n.tr('Grab site')}…",
                   command=self._grab_site_window).pack(side="left", padx=(8, 0))

        self._top_stats = ttk.Frame(self._top)
        ttk.Label(self._top_stats, text="Downloads:").pack(side="left", padx=(0, 4))
        self.lbl_counts = ttk.Label(
            self._top_stats, text="0 active · 0 queued · 0 paused · 0 finished"
        )
        self.lbl_counts.pack(side="left")
        ttk.Label(self._top_stats, text="Total speed:").pack(side="left", padx=(16, 4))
        self.lbl_speed = ttk.Label(self._top_stats, text="0 B/s")
        self.lbl_speed.pack(side="left")
        ttk.Label(self._top_stats, text="Global cap:").pack(side="left", padx=(16, 4))
        self.lbl_global = ttk.Label(
            self._top_stats,
            text=("unlimited" if bandwidth.get_global_limit_kbps() == 0
                  else f"{bandwidth.get_global_limit_kbps()} KB/s"))
        self.lbl_global.pack(side="left")
        self.lbl_bridge = ttk.Label(self._top_stats, text="Bridge: off",
                                     foreground="#666")
        self.lbl_bridge.pack(side="left", padx=(16, 0))

        self._reflow_top(stacked=False)
        self._top.bind("<Configure>", lambda e: e.width > 1 and self._on_top_configure(e.width))

        # Pack fixed bottom bars BEFORE the expandable body so shrinking the
        # window never clips the action buttons or status bar off the bottom.
        self.status = ttk.Label(self.root, text="Ready", anchor="w", justify="left")
        self.status.pack(side="bottom", fill="x", padx=8, pady=(0, 8))
        self.status.bind("<Configure>", self._on_status_configure)

        self._row2 = ttk.Frame(self.root, padding=8)
        self._row2.pack(side="bottom", fill="x")
        for key, cmd in (("Pause", self._pause_sel), ("Resume", self._resume_sel),
                         ("Cancel", self._cancel_sel)):
            ttk.Button(self._row2, text=i18n.tr(key), command=cmd).pack(
                side="left", padx=(0, 8))
        ttk.Button(self._row2, text=f"{i18n.tr('Delete')}…",
                   command=self._delete_dialog).pack(side="left", padx=(8, 0))
        ttk.Button(self._row2, text=f"{i18n.tr('Connections')}…",
                   command=self._connections_window).pack(side="left", padx=(8, 0))

        body = ttk.Frame(self.root)
        body.pack(side="top", fill="both", expand=True, padx=8, pady=4)
        cols = COLS + ("url",)
        self.tree = ttk.Treeview(body, columns=cols, show="headings", height=8)
        for c in cols:
            self.tree.heading(c, text=HDR[c])
            self.tree.column(c, width=self.col_mins[c], minwidth=self.col_mins[c],
                             anchor="w", stretch=False)
        vsb = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self._hsb = ttk.Scrollbar(body, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=self._hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        # Fit columns to the live window width so headers/cells never clip.
        self.tree.bind("<Configure>", lambda e: e.width > 1 and self._fit_columns())

        self.tree.bind("<Double-1>", lambda e: self._open_selected())

        # Per-row context menu: individual pause / resume / cancel on any row
        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Pause this download",
                              command=self._pause_sel)
        self.menu.add_command(label="Resume this download",
                              command=self._resume_sel)
        self.menu.add_command(label="Cancel & delete chunks",
                               command=self._cancel_sel)
        self.menu.add_command(label="Delete record(s)…",
                              command=self._delete_dialog)
        self.menu.add_separator()
        self.menu.add_command(label="View connections…",
                              command=self._connections_window)
        self.menu.add_command(label="Open file", command=self._open_selected)
        self.menu.add_command(label="Open folder",
                              command=self._open_folder_selected)
        theme_menu = tk.Menu(self.menu, tearoff=0)
        for t in theme_mod.THEMES:
            theme_menu.add_radiobutton(label=t.title(), variable=self._theme_var,
                                       value=t,
                                       command=lambda t=t: self._set_theme(t))
        self.menu.add_cascade(label="Theme", menu=theme_menu)
        self.tree.bind("<Button-3>", self._show_menu)

    def _reflow_top(self, stacked: bool):
        if self._top_stacked is stacked:
            return
        self._top_stacked = stacked
        self._top_btns.grid(row=0, column=0, sticky="w")
        if stacked:
            self._top_stats.grid(row=1, column=0, columnspan=2, sticky="w", padx=0, pady=(6, 0))
        else:
            self._top_stats.grid(row=0, column=1, columnspan=1, sticky="w", padx=(16, 0), pady=0)

    def _on_top_configure(self, width: int):
        needed = self._top_btns.winfo_reqwidth() + self._top_stats.winfo_reqwidth() + 32
        self._reflow_top(width < needed)

    def _on_status_configure(self, event):
        if event.width > 1 and abs(event.width - self._last_status_w) > 2:
            self._last_status_w = event.width
            self.status.configure(wraplength=max(200, event.width - 4))

    def _apply_geometry(self):
        """Set initial window size and minsize from actual measured widget sizes."""
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        btns_w = self._top_btns.winfo_reqwidth()
        stats_w = self._top_stats.winfo_reqwidth()
        row2_w = self._row2.winfo_reqwidth()
        single_top_w = btns_w + stats_w + 48
        min_w = min(sw - 64, max(btns_w + 32, stats_w + 32, row2_w + 32))
        bars_h = (
            self._top.winfo_reqheight()
            + self._row2.winfo_reqheight()
            + self.status.winfo_reqheight()
        )
        min_h = min(sh - 64, bars_h + self._row_h * 5 + 24)
        init_w = min(sw - 80, max(single_top_w, sum(self.col_mins.values()) + 40))
        init_h = min(sh - 80, max(self.root.winfo_reqheight() + 16, min_h + self._row_h * 3))
        self.root.minsize(min_w, min_h)
        self.root.geometry(f"{init_w}x{init_h}")

    def _fit_columns(self):
        """Size every column to the current window width (weight-proportional,
        with per-column minimums) so header/cell text is never clipped — the
        Treeview would otherwise squish columns when the window is narrow."""
        cols = list(COL_WEIGHTS)
        tree_w = self.tree.winfo_width() - 4
        min_sum = sum(self.col_mins.values())
        available = max(tree_w, min_sum)
        total_w = sum(COL_WEIGHTS.values())
        widths = dict(self.col_mins)
        surplus = available - min_sum
        if surplus > 0:
            for c in cols:
                widths[c] += int(surplus * COL_WEIGHTS[c] / total_w)
        for c in cols:
            self.tree.column(c, width=widths[c], minwidth=self.col_mins[c])
        need_hsb = tree_w < min_sum
        if need_hsb and not self._hsb_visible:
            self._hsb.grid(row=1, column=0, sticky="ew")
            self._hsb_visible = True
        elif not need_hsb and self._hsb_visible:
            self._hsb.grid_remove()
            self._hsb_visible = False

    def _add_dialog(self):
        d = tk.Toplevel(self.root)
        d.title("Add Downloads")
        d.transient(self.root)
        d.update_idletasks()
        try:
            d.grab_set()
        except tk.TclError:
            pass

        def add():
            out = save_dir.get().strip() or DEFAULT_DIR
            lim = limit.get().strip()
            try:
                lim_kbps = int(lim) if lim else 0
            except ValueError:
                lim_kbps = 0
            sha = sha256.get().strip().lower() or None
            prof_name = profile.get().strip()
            prof_base = None
            if prof_name:
                prof_base = (settings.get("profiles") or {}).get(
                    prof_name, {}).get("base")
            if self._enqueue(txt, out, conns.get(), lim_kbps,
                             auto_category=auto_cat.get(), sha256_expected=sha,
                             profile_base=prof_base):
                d.destroy()

        ttk.Button(d, text="Add", command=add).pack(
            side="bottom", fill="x", padx=12, pady=(0, 12)
        )

        f = ttk.Frame(d, padding=12)
        f.pack(side="top", fill="both", expand=True)
        ttk.Label(f, text="URLs (one per line):").pack(anchor="w")
        txt = tk.Text(f, height=5, width=56)
        txt.pack(fill="both", expand=True, pady=(4, 10))

        save_dir = tk.StringVar(value=DEFAULT_DIR)
        ttk.Label(f, text="Save to:").pack(anchor="w")
        ff = ttk.Frame(f)
        ff.pack(fill="x", pady=(4, 10))
        ent = ttk.Entry(ff, textvariable=save_dir)
        ent.pack(side="left", fill="x", expand=True)

        def browse():
            chosen = filedialog.askdirectory(
                parent=d, title="Choose download folder",
                initialdir=save_dir.get() or os.path.expanduser("~"))
            if chosen:
                save_dir.set(chosen)

        ttk.Button(ff, text="Browse…", command=browse).pack(side="left", padx=(6, 0))

        prof_names = ["(default folders)"] + sorted((settings.get("profiles") or {}).keys())
        profile = tk.StringVar(value=prof_names[0])
        pprof = ttk.Frame(f)
        pprof.pack(anchor="w", pady=(2, 8))
        ttk.Label(pprof, text="Save profile:").pack(side="left")
        ttk.Combobox(pprof, textvariable=profile, values=prof_names,
                     state="readonly", width=24).pack(side="left", padx=(6, 0))
        ttk.Label(pprof, text="categories are saved under the profile's "
                              "folder").pack(side="left", padx=(8, 0))

        conns = tk.IntVar(value=DEFAULT_CONNS)
        crow = ttk.Frame(f)
        crow.pack(anchor="w")
        ttk.Label(crow, text="Connections:").pack(side="left")
        ttk.Spinbox(crow, from_=1, to=32, textvariable=conns, width=4).pack(
            side="left", padx=(4, 0))

        limit = tk.StringVar(value="")
        lrow = ttk.Frame(f)
        lrow.pack(anchor="w")
        ttk.Label(lrow, text="Speed limit (KB/s):").pack(side="left")
        ttk.Entry(lrow, textvariable=limit, width=6).pack(side="left", padx=(4, 6))
        ttk.Label(lrow, text="blank = no limit").pack(side="left")

        sha256 = tk.StringVar(value="")
        srow = ttk.Frame(f)
        srow.pack(anchor="w")
        ttk.Label(srow, text="Expected SHA-256:").pack(side="left")
        ttk.Entry(srow, textvariable=sha256, width=40).pack(side="left", padx=(4, 6))
        ttk.Label(srow, text="optional, single URL — verify on finish").pack(side="left")

        auto_cat = tk.BooleanVar(value=bool(settings.get("auto_category", True)))
        ttk.Checkbutton(
            f,
            text="Sort into category folders (Documents / Music / Video / "
                 "Pictures, else Downloads)",
            variable=auto_cat,
        ).pack(anchor="w", pady=(2, 0))

        d.update_idletasks()
        sw = d.winfo_screenwidth()
        sh = d.winfo_screenheight()
        d.minsize(min(sw - 64, d.winfo_reqwidth()), min(sh - 64, d.winfo_reqheight()))

    @staticmethod
    def _runner(r):
        """Thread target: run a Task, surfacing unexpected errors to the UI."""
        try:
            r.task.start()
        except Exception as e:
            r.task.error = str(e)
            r.task.q.put(("failed", r.task, {"error": str(e)}))

    def _add_row(self, url, task, status):
        """Insert one table row for a task in the given initial status."""
        r = Row(url)
        r.task = task
        r.thread = threading.Thread(target=self._runner, args=(r,), daemon=True)
        b = task.progress_bytes()
        total = task.total
        r.item = self.tree.insert("", "end", values=(
            _glyph(r.name), r.name, _human(total), _human(b),
            f"{100 * b / total:.1f}%" if total else "?",
            "—", "—", status, url))
        r.status = status
        self.rows.append(r)
        self._retag_row(r)
        return r

    def _add_urls(self, urls, out_dir, n=DEFAULT_CONNS, limit_kbps=0,
                   auto_category=False, name_hint=None, sha256_expected=None,
                   profile_base=None):
        """Add URL(s) to the table: dedupe against existing rows, adopt any
        interrupted work found in the workdir. When ``auto_category`` is set,
        each URL's destination is chosen by its file's category instead of
        ``out_dir``. ``profile_base`` (a save-folder profile) wins over both:
        files are category-sorted under ``profile_base/<Label>``.
        ``name_hint`` (browser's original filename) is preferred
        over the URL-derived name. ``sha256_expected`` verifies the result.
        ftp:// URLs download via FtpTask (one connection, resumable).
        For http(s)/media URLs, a remembered per-host connection count
        (from a previous download) is used instead of the default ``n`` —
        unless the caller explicitly passed a non-default value.
        Returns (added, resumed, skipped, remembered)."""
        overrides = settings.get("category_dirs") or {}
        known = {r.url for r in self.rows}
        added = resumed = skipped = remembered = 0
        for u in urls:
            u = u.strip()
            if not u or u in known:
                if u:
                    skipped += 1         # one row per URL — never a duplicate
                continue
            known.add(u)
            path, st = find_by_url(u)    # interrupted work left in the workdir?
            if st:
                t = Task.adopt(path, q=self.q)
                if t:
                    self._add_row(u, t, "interrupted")
                    resumed += 1
                else:
                    skipped += 1
                continue
            if profile_base:
                dest = categories.destination_for(
                    name_from_url(u), overrides, base=profile_base)
            elif auto_category:
                dest = categories.destination_for(
                    name_from_url(u), overrides)
            else:
                dest = out_dir
            os.makedirs(dest, exist_ok=True)
            if u.startswith("ftp://"):
                t = grabber.FtpTask(u, dest, q=self.q, name_hint=name_hint)
            else:
                # remembered default for this host, unless the caller
                # explicitly asked for a specific number
                rc = history.url_conns_recall(u)
                n_use = n if n != DEFAULT_CONNS else (rc or n)
                if n_use != n:
                    remembered += 1
                history.url_conns_remember(u, n_use)
                if media.is_media_url(u) and media.available():
                    t = media.MediaTask(u, dest, n=n_use, q=self.q,
                                        limit_kbps=limit_kbps)
                else:
                    t = Task(u, dest, n=n_use, q=self.q, limit_kbps=limit_kbps,
                             name_hint=name_hint,
                             sha256_expected=sha256_expected)
            self._add_row(u, t, "queued")
            added += 1
        return added, resumed, skipped, remembered

    def _enqueue(self, txt, out_dir, n, limit_kbps=0, auto_category=False,
                 sha256_expected=None, profile_base=None):
        urls = [u.strip() for u in txt.get("1.0", "end").splitlines() if u.strip()]
        if not urls:
            return False
        if auto_category:
            settings.set_many({"auto_category": True})
        else:
            settings.set_many({"auto_category": False})
        if sha256_expected and len(urls) > 1:
            self.status.config(text="SHA-256 is applied to the first URL only "
                                    "(one expected digest per download)")
        added, resumed, skipped, rem = self._add_urls(
            urls, out_dir, n, limit_kbps, auto_category,
            sha256_expected=(sha256_expected if len(urls) == 1 else None),
            profile_base=profile_base)
        msgs = []
        if added:
            m = f"added {added}"
            if rem:
                m += f" · {rem} with remembered connections"
            msgs.append(m)
        if resumed:
            msgs.append(f"resumed {resumed} interrupted")
        if skipped:
            msgs.append(f"skipped {skipped} duplicate(s)")
        self.status.config(text=" · ".join(msgs) if msgs else "Nothing to add")
        return bool(added or resumed)

    def _scan_resumable(self):
        """On startup, list interrupted downloads (workdir sidecar + .part,
        destination final file missing) so the user can resume or discard them.

        Partials live in the global workdir (~/.cache/mtd), so user folders
        are never scanned and never hold .part files.
        """
        from ..engine import state as _state
        seen = set()
        found = 0
        for path, st in scan_resumable():
            key = (st.get("url"), st.get("save_dir"))
            if key in seen:
                _state.prune(st)   # duplicate entry for same URL+dest: keep one
                continue
            seen.add(key)
            t = Task.adopt(path, q=self.q)
            if t is None:
                continue
            self._add_row(st.get("url") or st.get("final_name", ""), t, "interrupted")
            found += 1
        if found:
            self.status.config(
                text=f"Found {found} interrupted download(s) — "
                     f"select and Resume to continue, or Cancel to discard.")

    # ---------- actions ----------

    def _selected(self):
        sel = self.tree.selection()
        return [r for r in self.rows if r.item in sel]

    def _pause_sel(self):
        for r in self._selected():
            if r.task and r.task.running():
                r.task.pause()
                r.status = "paused"

    def _pause_all(self):
        for r in self.rows:
            if r.task and r.task.running():
                r.task.pause()
                r.status = "paused"

    def _resume_row(self, r):
        if r.status == "paused" and r.task:
            # the original worker thread is blocked on the pause flag;
            # clearing it resumes it in place
            r.task.resume()
            r.status = ("streaming"
                        if getattr(r.task, "mode", None) == "stream"
                        else "downloading")
        elif r.status == "interrupted" and r.thread is not None:
            # adopted from a sidecar: hand it to the scheduler, which starts
            # it within the concurrency cap
            r.status = "queued"

    def _resume_sel(self):
        for r in self._selected():
            self._resume_row(r)

    def _resume_all(self):
        for r in self.rows:
            self._resume_row(r)

    def _cancel_sel(self):
        for r in self._selected():
            if r.status == "interrupted" and r.thread is not None:
                # never started: start it already stopped so it cleans up
                r.task.cancel()
                r.thread.start()
                r.status = "canceling"
            elif r.task and (r.task.running() or r.status == "paused"):
                r.task.cancel()
                r.status = "canceling"
        self.status.config(text="Canceling…")

    def _delete_dialog(self):
        sel = self._selected()
        if not sel:
            self.status.config(text="Select one or more rows to delete")
            return
        d = tk.Toplevel(self.root)
        d.title("Delete downloads")
        d.transient(self.root)
        d.update_idletasks()
        try:
            d.grab_set()
        except tk.TclError:
            pass
        f = ttk.Frame(d, padding=14)
        f.pack(fill="both", expand=True)
        n_files = sum(1 for r in sel if r.status == "done"
                      and r.task and r.task.final_name and os.path.exists(
                          os.path.join(r.task.save_dir, r.task.final_name)))
        ttk.Label(f, text=f"Delete {len(sel)} download record(s)?",
                  anchor="w").pack(anchor="w")
        del_files = tk.BooleanVar(value=False)
        del_hist = tk.BooleanVar(value=False)
        if n_files:
            ttk.Checkbutton(f, text=f"Also delete {n_files} finished file(s)",
                            variable=del_files).pack(anchor="w")
        ttk.Checkbutton(f, text="Also remove from history",
                        variable=del_hist).pack(anchor="w")

        def ok():
            self._delete_selected(sel, del_files.get(), del_hist.get())
            d.destroy()

        btns = ttk.Frame(d)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="Delete", command=ok).pack(side="right")
        ttk.Button(btns, text="Cancel", command=d.destroy).pack(side="right", padx=(0, 8))

    def _delete_selected(self, rows, delete_files=False, delete_history=False):
        """Remove rows; optionally delete finished files and history records."""
        removed = 0
        for r in rows:
            if r.item:
                self.tree.delete(r.item)
            self.rows.remove(r)
            removed += 1
            t = r.task
            if t is None:
                continue
            if delete_files and r.status == "done" and t.final_name:
                p = os.path.join(t.save_dir, t.final_name)
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        if delete_history:
            history.drop([r.url for r in rows])
        self.status.config(
            text=f"Deleted {removed} record(s)"
                 + (" (files included)" if delete_files else "")
                 + (" (history included)" if delete_history else ""))

    def _open_selected(self):
        for r in self._selected():
            t = r.task
            if t and t.final_name:
                final = os.path.join(t.save_dir, t.final_name)
                if os.path.exists(final):
                    self._open_path(final)

    def _open_folder_selected(self):
        for r in self._selected():
            if r.task:
                self._open_path(r.task.save_dir)

    def _show_menu(self, event):
        sel = self.tree.selection()
        if not sel:
            item = self.tree.identify_row(event.y)
            if not item:
                return
            self.tree.selection_clear(0, "end")
            self.tree.selection_set(item)
        self.menu.tk_popup(event.x_root, event.y_root)

    # ---------- connections window ----------

    def _pick_row_for_view(self):
        sel = self._selected()
        if sel:
            return sel[0]
        return next((r for r in self.rows if r.task and r.status in
                     ("downloading", "queued", "paused", "interrupted")), None)

    def _connections_window(self):
        r = self._pick_row_for_view()
        if r is None or r.task is None:
            self.status.config(text="Select a download to view its connections")
            return
        task = r.task
        w = tk.Toplevel(self.root)
        w.title(f"Connections — {r.name}")
        w.transient(self.root)
        w.resizable(True, True)
        f = ttk.Frame(w, padding=10)
        f.pack(fill="both", expand=True)

        def note_text(task):
            if task.mode == "media":
                return ("media (yt-dlp)   ·   resume via yt-dlp partial   ·   "
                        "ffmpeg merge of video+audio")
            if getattr(task, "mode", None) == "stream":
                return (f"live stream capture ({task.kind})   ·   browser "
                        "playback is NOT paused   ·   saved when the stream ends")
            mode_txt = (f"{task.connections_used} parallel connection(s)"
                        if task.mode == "segments" else "single connection")
            range_txt = ("range/resume: yes" if task.range_ok
                         else "range/resume: NO — restarts from 0 if interrupted")
            parallel_txt = ("   ·   server rejected parallel ranges"
                            if task.parallel_supported is False and task.mode == "single"
                            else "")
            return f"{mode_txt}   ·   {range_txt}{parallel_txt}"

        note = ttk.Label(f, text=note_text(task), anchor="w")
        note.pack(fill="x", anchor="w", pady=(0, 6))

        cols = ("conn", "range", "prog", "pct", "speed", "state")
        tv = ttk.Treeview(f, columns=cols, show="headings", height=10)
        for c, t, wd in (("conn", "#", 40), ("range", "Byte range", 150),
                         ("prog", "Progress", 150), ("pct", "%", 55),
                         ("speed", "Speed", 90), ("state", "State", 80)):
            tv.heading(c, text=t)
            tv.column(c, width=wd, anchor="w")
        vsb = ttk.Scrollbar(f, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=vsb.set)
        tv.pack(side="left", fill="both", expand=True)
        vsb.pack(side="left", fill="y")

        merge_lbl = ttk.Label(f, text="", anchor="w")
        merge_lbl.pack(fill="x", anchor="w", pady=(6, 0))

        w.task_ref = task
        w.tv, w.merge_lbl, w.note = tv, merge_lbl, note

        def refresh():
            if not w.winfo_exists():
                return
            note.config(text=note_text(task))
            conns = task.connections_view()
            tv.delete(*tv.get_children())
            for c in conns:
                tv.insert("", "end", values=(
                    c["idx"],
                    f"{_human(c['start'])} – {_human(c['end'])}",
                    f"{_human(c['done'])} / {_human(c['span'])}" if c["span"] else "—",
                    f"{c['pct']:.1f}%",
                    _human(c["speed"]) + "/s" if c["speed"] > 0 else "—",
                    c["state"]))
            mv = task.merge_view()
            dest = (os.path.join(task.save_dir, mv["dest"])
                    if mv["dest"] else task.save_dir)
            if task.mode == "media":
                merge_lbl.config(text={
                    "pending": f"yt-dlp streaming + ffmpeg merge → {mv['dest'] or '…'}",
                    "merging": f"ffmpeg merging video + audio → {mv['dest']} …",
                    "done": f"Media download complete ✓  →  {dest}",
                    "canceled": "Media download canceled",
                }[mv["state"]])
            elif getattr(task, "mode", None) == "stream":
                merge_lbl.config(text={
                    "pending": "Capturing live stream — saved when the "
                               "browser ends it" + (f" ({mv['dest']})"
                                                    if mv["dest"] else ""),
                    "merging": "Assembling captured stream …",
                    "done": f"Stream saved ✓  →  {dest}",
                    "canceled": "Stream capture canceled",
                }[mv["state"]])
            else:
                merge_lbl.config(text={
                    "pending": f"Combine & move: waiting for all connections → "
                               f"{mv['dest'] or '…'}",
                    "merging": f"Combine & move: assembling final file → {mv['dest']} …",
                    "done": f"Combine & move: complete ✓  →  {dest}",
                    "canceled": "Combine & move: canceled",
                }[mv["state"]])
            try:
                w.after(500, refresh)
            except tk.TclError:
                return                  # window closed

        refresh()
        return w

    # ---------- settings ----------

    def _settings_dialog(self):
        d = tk.Toplevel(self.root)
        d.title("Settings")
        d.transient(self.root)
        d.update_idletasks()
        try:
            d.grab_set()
        except tk.TclError:
            pass
        f = ttk.Frame(d, padding=14)
        f.pack(fill="both", expand=True)

        # --- global bandwidth ---
        sec = ttk.LabelFrame(f, text="Bandwidth")
        sec.pack(fill="x")
        inner = ttk.Frame(sec, padding=6)
        inner.pack(fill="x")
        cur = bandwidth.get_global_limit_kbps()
        glbl = tk.StringVar(value=str(cur) if cur else "")
        ttk.Label(inner, text="Global limit (KB/s), blank = unlimited:").pack(anchor="w")
        inner2 = ttk.Frame(inner)
        inner2.pack(anchor="w")
        ttk.Entry(inner2, textvariable=glbl, width=10).pack(side="left")
        ttk.Label(inner2, text="applies to all downloads at once").pack(
            side="left", padx=(8, 0))

        # --- proxy ---
        psec = ttk.LabelFrame(f, text="Proxy")
        psec.pack(fill="x", pady=(10, 0))
        pinner = ttk.Frame(psec, padding=6)
        pinner.pack(fill="x")
        proxy_var = tk.StringVar(value=settings.get("proxy") or "")
        ttk.Label(pinner, text="Proxy:").pack(anchor="w")
        prorow = ttk.Frame(pinner)
        prorow.pack(fill="x", pady=(4, 2))
        ttk.Entry(prorow, textvariable=proxy_var, width=34).pack(side="left")
        ttk.Label(prorow,
                  text="e.g. http://127.0.0.1:10808   (blank = direct)").pack(
                      side="left", padx=(8, 0))
        ttk.Label(pinner, anchor="w", justify="left", wraplength=360,
                  text="All downloads, probes and media (yt-dlp) go through "
                       "this proxy. HTTPS is tunnelled with CONNECT.").pack(
                      anchor="w")

        # --- appearance ---
        asec = ttk.LabelFrame(f, text="Appearance")
        asec.pack(fill="x", pady=(10, 0))
        ainner = ttk.Frame(asec, padding=6)
        ainner.pack(fill="x")
        ttk.Label(ainner, text="Theme:").pack(side="left")
        ttk.Combobox(ainner, textvariable=self._theme_var,
                     values=list(theme_mod.THEMES), state="readonly",
                     width=12).pack(side="left", padx=(4, 8))
        c2t = tk.BooleanVar(value=bool(settings.get("close_to_tray", False)))
        ttk.Checkbutton(ainner, text="Keep running in tray when the window closes",
                        variable=c2t).pack(anchor="w")
        lang_row = ttk.Frame(ainner)
        lang_row.pack(anchor="w", pady=(6, 0))
        lang_codes = i18n.languages()
        lang_names = [i18n.native_names().get(c, c) for c in lang_codes]
        init_code = settings.get("language", "auto")
        if init_code not in lang_codes:
            init_code = "auto"
        lang_var = tk.StringVar(value=lang_names[lang_codes.index(init_code)])
        ttk.Label(lang_row, text=i18n.tr("Language") + ":").pack(side="left")
        ttk.Combobox(lang_row, textvariable=lang_var,
                     values=lang_names, state="readonly",
                     width=14).pack(side="left", padx=(4, 0))

        def _lang_code():
            try:
                return lang_codes[lang_names.index(lang_var.get())]
            except (ValueError, IndexError):
                return "auto"

        # --- categories ---
        csec = ttk.LabelFrame(f, text="Category folders")
        csec.pack(fill="x", pady=(10, 0))
        cinner = ttk.Frame(csec, padding=6)
        cinner.pack(fill="x")
        defaults = categories.default_dirs()
        overrides = settings.get("category_dirs") or {}
        cat_vars = {}
        for cat in categories.CATEGORIES:
            row = ttk.Frame(cinner)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=f"{categories.label(cat)}:", width=10).pack(
                side="left")
            v = tk.StringVar(value=overrides.get(cat) or defaults[cat])
            cat_vars[cat] = v
            ttk.Entry(row, textvariable=v, width=40).pack(side="left", fill="x",
                                                          expand=True)
            ttk.Button(row, text="…", width=3,
                       command=lambda var=v: var.set(
                           filedialog.askdirectory(
                               parent=d, initialdir=var.get() or os.path.expanduser("~"))
                           or var.get())).pack(side="left", padx=(4, 0))
        auto_var = tk.BooleanVar(value=bool(settings.get("auto_category", True)))
        ttk.Checkbutton(cinner, text="Sort new downloads into category folders",
                        variable=auto_var).pack(anchor="w", pady=(6, 0))

        # --- save-folder profiles ---
        ssec = ttk.LabelFrame(f, text="Save folder profiles")
        ssec.pack(fill="x", pady=(10, 0))
        sinner = ttk.Frame(ssec, padding=6)
        sinner.pack(fill="x")
        prof_rows: list = []          # (name_var, base_var, frame)

        def add_prof_row(name="", base=""):
            row = ttk.Frame(sinner)
            row.pack(fill="x", pady=2)
            nv = tk.StringVar(value=name)
            bv = tk.StringVar(value=base)
            ttk.Entry(row, textvariable=nv, width=12,
                      justify="center").pack(side="left")
            ttk.Entry(row, textvariable=bv, width=36).pack(side="left",
                                                           fill="x",
                                                           expand=True,
                                                           padx=4)
            def _browse():
                chosen = filedialog.askdirectory(
                    parent=d, initialdir=bv.get() or os.path.expanduser("~"))
                if chosen:
                    bv.set(chosen)
            ttk.Button(row, text="…", width=3, command=_browse).pack(
                side="left")
            def _del():
                row.destroy()
                prof_rows.remove((nv, bv, row))
            ttk.Button(row, text="✕", width=2, command=_del).pack(
                side="left", padx=(4, 0))
            prof_rows.append((nv, bv, row))

        for pname, pval in sorted((settings.get("profiles") or {}).items()):
            add_prof_row(pname, pval.get("base", ""))
        add_prof_row()                 # one empty row ready to fill in
        ttk.Label(sinner, anchor="w", wraplength=380,
                  text="A profile is a base folder: files are sorted into "
                       "<profile>/Documents, /Music, /Video, /Pictures "
                       "(other files go to the profile folder itself). "
                       "Pick a profile in the Add-downloads dialog.").pack(
            anchor="w", pady=(4, 0))

        # --- browser bridge ---
        bsec = ttk.LabelFrame(f, text="Browser integration")
        bsec.pack(fill="x", pady=(10, 0))
        binner = ttk.Frame(bsec, padding=6)
        binner.pack(fill="x")
        br_en = tk.BooleanVar(value=bool(settings.get("bridge_enabled", True)))
        ttk.Checkbutton(binner, text="Enable browser bridge (localhost only)",
                        variable=br_en).pack(anchor="w")
        br_port = tk.StringVar(
            value=str(settings.get("bridge_port", DEFAULT_PORT)))
        pro = ttk.Frame(binner)
        pro.pack(anchor="w", pady=(4, 0))
        ttk.Label(pro, text="Port:").pack(side="left")
        ttk.Entry(pro, textvariable=br_port, width=7).pack(side="left", padx=(4, 8))
        ttk.Label(pro, text="point your browser extension at this port").pack(
            side="left")

        def save():
            raw = glbl.get().strip()
            try:
                kbps = int(raw) if raw else 0
            except ValueError:
                kbps = bandwidth.get_global_limit_kbps()
            bandwidth.set_global_limit_kbps(kbps)
            self.lbl_global.config(
                text=("unlimited" if kbps == 0 else f"{kbps} KB/s"))

            settings.set_many({
                "auto_category": bool(auto_var.get()),
                "category_dirs": {c: v.get().strip()
                                  for c, v in cat_vars.items() if v.get().strip()},
                "proxy": proxy_var.get().strip(),
                "theme": self._theme_var.get(),
                "close_to_tray": bool(c2t.get()),
                "language": _lang_code(),
                "profiles": {nv.get().strip(): {"base": bv.get().strip()}
                             for nv, bv, _row in prof_rows
                             if nv.get().strip() and bv.get().strip()},
            })
            from ..engine import net as _net
            _net.set_proxy(proxy_var.get().strip())
            self._set_theme(self._theme_var.get())
            i18n.set_language(_lang_code())   # relabels on next open

            was_enabled = self.bridge is not None
            new_enabled = bool(br_en.get())
            try:
                new_port = int(br_port.get().strip() or 0) or DEFAULT_PORT
            except ValueError:
                new_port = DEFAULT_PORT
            settings.set_many({"bridge_enabled": new_enabled,
                               "bridge_port": new_port})
            self._apply_bridge_setting(new_enabled, new_port, was_enabled)
            self.status.config(text="Settings saved")
            d.destroy()

        ttk.Button(d, text="Save", command=save).pack(
            side="bottom", fill="x", padx=14, pady=(10, 12))

    def _apply_bridge_setting(self, enabled, port, was_running):
        """(Re)start or stop the browser bridge to match the settings dialog."""
        if was_running and not enabled:
            self._stop_bridge()
            self.lbl_bridge.config(text="Bridge: off")
            return
        if not was_running and enabled:
            b = Bridge(self._on_bridge_download, port,
                       on_stream=self._on_bridge_stream)
            try:
                b.start()
            except OSError:
                b.stop()
                self.lbl_bridge.config(text="Bridge: off (port busy?)")
                return
            self.bridge = b
            self.lbl_bridge.config(text=f"Bridge: port {b.port}")

    # ---------- history ----------

    @staticmethod
    def _fmt_ts(ts):
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "—"

    def _history_window(self):
        w = tk.Toplevel(self.root)
        w.title("Download History")
        w.transient(self.root)
        w.geometry("960x420")
        outer = ttk.Frame(w, padding=8)
        outer.pack(fill="both", expand=True)

        bar = ttk.Frame(outer)
        bar.pack(fill="x")
        q = tk.StringVar()
        ent = ttk.Entry(bar, textvariable=q, width=28)
        ent.pack(side="left")
        ent.bind("<Return>", lambda e: self._history_fill(w))
        ttk.Button(bar, text="Search", command=lambda: self._history_fill(w)).pack(side="left", padx=(6, 12))
        ttk.Button(bar, text="Retry", command=lambda: self._history_retry(w)).pack(side="left")
        ttk.Button(bar, text="Open file", command=lambda: self._history_open(w, True)).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="Open folder", command=lambda: self._history_open(w, False)).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="Clear", command=lambda: self._history_clear(w)).pack(side="right")

        cols = ("date", "name", "size", "dur", "avg", "sha", "path")
        tv = ttk.Treeview(outer, columns=cols, show="headings", height=14)
        for c, txt, wdt, st in (("date", "Date", 120, False), ("name", "Name", 180, True),
                                 ("size", "Size", 64, False), ("dur", "Time", 56, False),
                                 ("avg", "Avg speed", 80, False), ("sha", "SHA-256", 120, False),
                                 ("path", "Saved to", 260, True)):
            tv.heading(c, text=txt)
            tv.column(c, width=wdt, anchor="w", stretch=st)
        vsb = ttk.Scrollbar(outer, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=vsb.set)
        tv.pack(side="left", fill="both", expand=True, pady=(6, 0))
        vsb.pack(side="left", fill="y", pady=(6, 0))
        w.tv, w.q = tv, q
        self._history_fill(w)
        tv.bind("<Double-1>", lambda e: self._history_open(w, True))

    def _changelog_window(self):
        w = tk.Toplevel(self.root)
        w.title(f"Changelog — Multi-Thread Downloader {mt.__version__}")
        w.transient(self.root)
        w.geometry("720x460")
        outer = ttk.Frame(w, padding=8)
        outer.pack(fill="both", expand=True)

        txt = tk.Text(outer, wrap="word", relief="flat",
                      font=("TkDefaultFont", 10), background=w.cget("bg"))
        vsb = ttk.Scrollbar(outer, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=vsb.set)
        txt.pack(side="left", fill="both", expand=True)
        vsb.pack(side="left", fill="y")

        for v, items in changelog.ENTRIES:
            txt.insert("end", f"{v}  ", ("ver",))
            for it in items:
                txt.insert("end", f"•  {it}\n", "item")
            txt.insert("end", "\n")
        txt.configure(state="disabled")
        txt.tag_configure("ver", font=("TkDefaultFont", 11, "bold"))
        w.bind("<Escape>", lambda e: w.destroy())
        ttk.Button(outer, text=i18n.tr("Close"), command=w.destroy
                   ).pack(side="bottom", pady=(8, 0))
        return w

    def _grab_site_window(self):
        """Site grabber / down-them-all: list every file an index page
        (HTTP) or an FTP directory exposes, then queue them all at once —
        100 videos, 100 PDFs, whatever the index holds. Each file becomes
        one row: ftp:// → FtpTask, http(s):// → Task."""
        w = tk.Toplevel(self.root)
        w.title("Grab Site")
        w.transient(self.root)
        w.geometry("760x480")
        f = ttk.Frame(w, padding=10)
        f.pack(fill="both", expand=True)

        row1 = ttk.Frame(f)
        row1.pack(fill="x")
        ttk.Label(row1, text="Index URL:").pack(side="left")
        url_var = tk.StringVar()
        ent = ttk.Entry(row1, textvariable=url_var, width=40)
        ent.pack(side="left", fill="x", expand=True, padx=(6, 0))
        ttk.Label(row1, text="http(s)://… or ftp://…").pack(side="left", padx=(8, 0))

        row2 = ttk.Frame(f)
        row2.pack(fill="x", pady=(6, 0))
        ttk.Label(row2, text="Depth:").pack(side="left")
        depth = tk.IntVar(value=0)
        ttk.Spinbox(row2, from_=0, to=5, textvariable=depth, width=3).pack(
            side="left", padx=(4, 12))
        ttk.Label(row2, text="Limit:").pack(side="left")
        lim_var = tk.StringVar(value="0")
        ttk.Entry(row2, textvariable=lim_var, width=6).pack(side="left", padx=(4, 8))
        ttk.Label(row2, text="0 = no limit").pack(side="left")

        mid = ttk.Frame(f)
        mid.pack(fill="both", expand=True, pady=(8, 0))
        results_box = tk.Listbox(mid, selectmode="extended",
                                 exportselection=False)
        vsb = ttk.Scrollbar(mid, orient="vertical", command=results_box.yview)
        results_box.configure(yscrollcommand=vsb.set)
        results_box.pack(side="left", fill="both", expand=True)
        vsb.pack(side="left", fill="y")

        status_lbl = ttk.Label(f, text="", anchor="w")
        status_lbl.pack(fill="x", pady=(4, 0))

        file_urls: list[str] = []
        w.results_box = results_box
        w.status_lbl = status_lbl
        w.file_urls = file_urls

        def sel_urls():
            return [file_urls[i] for i in results_box.curselection()]

        def add_many(urls, label):
            if not urls:
                status_lbl.config(text="Select at least one file first")
                return
            auto = bool(settings.get("auto_category", True))
            a, res, sk, _rem = self._add_urls(
                urls, DEFAULT_DIR, auto_category=auto)
            status_lbl.config(
                text=f"{label}: added {a}, resumed {res}, skipped {sk} "
                     f"duplicate(s)")
            w.destroy()

        def do_list():
            u = url_var.get().strip()
            if not u:
                status_lbl.config(text="Enter an index URL")
                return
            try:
                lim = int(lim_var.get().strip() or "0")
            except ValueError:
                lim = 0
            status_lbl.config(text="Listing…")
            results_box.delete(0, "end")
            del file_urls[:]
            btn_list.configure(state="disabled")

            def worker():
                try:
                    items = grabber.list_index(u, depth.get(), lim)
                except Exception as e:                       # noqa: BLE001
                    w.after(0, lambda: self._grab_list_done(
                        w, None, None, str(e), btn_list))
                    return

                def apply():
                    if not w.winfo_exists():
                        return
                    self._grab_list_done(w, items, None, None, btn_list)

                w.after(0, apply)

            threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _grab_list_done(w, items, _err, errmsg, btn_list):
        """Apply a finished/failed listing on the main thread."""
        results_box = w.results_box
        status_lbl = w.status_lbl
        if errmsg:
            status_lbl.config(text=f"List failed: {errmsg}")
            btn_list.configure(state="normal")
            return
        for _, n, _ in items:
            results_box.insert("end", n)
        fl = [i[0] for i in items if not i[2]]
        ndirs = sum(1 for i in items if i[2])
        w.file_urls.extend(fl)
        status_lbl.config(text=f"{len(fl)} file(s), {ndirs} dir(s) under the "
                               f"index")
        btn_list.configure(state="normal")

        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(8, 0))
        ttk.Button(bar, text="Select all",
                   command=lambda: results_box.select_set(0, "end")).pack(
            side="left")
        ttk.Button(bar, text="Add selected",
                   command=lambda: add_many(sel_urls(), "Selected")).pack(
            side="left", padx=(6, 0))
        ttk.Button(bar, text="Add all",
                   command=lambda: add_many(list(file_urls), "All")).pack(
            side="left", padx=(6, 0))
        btn_list = ttk.Button(bar, text="List…", command=do_list)
        btn_list.pack(side="right")
        ttk.Button(bar, text="Close", command=w.destroy).pack(
            side="right", padx=(0, 6))

    def _history_fill(self, w):
        tv = getattr(w, "tv", None)
        if tv is None:
            return
        tv.delete(*tv.get_children())
        recs = history.search(w.q.get() if hasattr(w, "q") else "")
        w.recs = recs
        for rec in recs:
            total = rec.get("total") or 0
            secs = rec.get("seconds") or 0
            avg = _human(total / secs) + "/s" if secs > 0 else "—"
            sha = rec.get("sha256") or ""
            tv.insert("", "end", values=(
                self._fmt_ts(rec.get("ts")), rec.get("name", ""),
                _human(total), _dur(secs), avg,
                (sha[:12] + "…" if len(sha) > 12 else (sha or "—")),
                rec.get("path", "")))

    def _history_sel(self, w):
        tv = w.tv
        sel = tv.selection()
        if not sel:
            return None
        return w.recs[int(tv.index(sel))]

    def _history_retry(self, w):
        rec = self._history_sel(w)
        if not rec:
            return
        url = rec.get("url")
        out = os.path.dirname(rec.get("path", "")) or DEFAULT_DIR
        added, resumed, skipped, _rem = self._add_urls([url], out)
        what = ("added" if added else "resumed" if resumed else "already in list")
        self.status.config(text=f"History: {what} {rec.get('name')}")
        w.destroy()

    def _history_open(self, w, want_file):
        rec = self._history_sel(w)
        if not rec:
            return
        p = rec.get("path", "")
        target = p if want_file else os.path.dirname(p)
        if target and os.path.exists(target):
            self._open_path(target)

    def _history_clear(self, w):
        history.clear()
        self._history_fill(w)
        self.status.config(text="Download history cleared.")

    @staticmethod
    def _open_path(p):
        if os.name == "nt":
            os.startfile(p)
        elif "darwin" in os.uname().sysname.lower():
            os.system(f'open "{p}"')
        else:
            os.system(f'xdg-open "{p}" >/dev/null 2>&1 &')

    # ---------- poll loop ----------

    def _n_active(self):
        return sum(1 for r in self.rows if r.status == "downloading")

    def _alive(self):
        try:
            return self.root.winfo_exists()
        except tk.TclError:
            return 0

    def _poll(self):
        if not self._alive():
            return
        # drain browser-bridge requests (thread-safe queue, Tk on main thread)
        try:
            while True:
                req = self._bridge_q.get_nowait()
                self._add_urls([req["url"]], req["save_dir"], req["connections"],
                               req["limit_kbps"], auto_category=False,
                               name_hint=req.get("name_hint"))
        except queue.Empty:
            pass
        # drain stream-capture requests (from the bridge's thread)
        try:
            while True:
                self._stream_op(self._stream_q.get_nowait())
        except queue.Empty:
            pass
        # drain tray actions (from the D-Bus thread) + refresh its tooltip
        if self.tray is not None:
            try:
                while True:
                    self._tray_action(self.tray.event_queue.get_nowait())
                    if not self._alive():
                        return               # "quit" destroyed the window
            except queue.Empty:
                pass
            if self._alive():
                self._tray_tooltip()
        try:
            while True:
                etype, task, kw = self.q.get_nowait()
                self._on_event(etype, task, kw)
        except queue.Empty:
            pass
        # scheduler: start queued rows while under the concurrency cap
        if self._n_active() < MAX_ACTIVE:
            for r in self.rows:
                if self._n_active() >= MAX_ACTIVE:
                    break
                if r.status == "queued" and r.thread is not None:
                    r.thread.start()
                    r.status = "downloading"
        for r in self.rows:
            self._refresh(r)
        self._refresh_counts()
        try:
            self.root.after(POLL_MS, self._poll)
        except tk.TclError:
            return                      # window already closed

    def _on_event(self, etype, task, kw):
        r = next((x for x in self.rows if x.task is task), None)
        if r is None:
            return
        if etype == "start":
            # Media tasks resolve their (title) final name only at start:
            # refresh the row's display name.
            if task.mode == "media" and kw.get("final_name") and r.name != kw["final_name"]:
                r.name = kw["final_name"]
                try:
                    self.tree.set(r.item, "name", r.name)
                    self._retag_row(r)
                except (tk.TclError, ValueError):
                    pass
            # Surface whether this server allows resuming (HTTP Range).
            if task.total is not None and not task.range_ok:
                self.status.config(
                    text=f"{task.final_name or task.id}: server does not support "
                         f"HTTP Range — downloading as one stream; if interrupted "
                         f"it restarts from the beginning.")
            return
        if etype == "progress":
            r.hist.append((kw["ts"], kw["bytes"]))
            while r.hist and kw["ts"] - r.hist[0][0] > HIST:
                r.hist.popleft()
        elif etype == "done":
            r.status = "done"
            r.hist.clear()
            sha = kw.get("sha256") or ""
            verified = (" · SHA-256 verified ✓"
                        if getattr(task, "sha256_expected", None) and sha else
                        (f" · SHA-256 {sha[:10]}…" if sha else ""))
            self.status.config(
                text=f"Done: {kw['path']} "
                     f"({_human(kw.get('total'))} in {_dur(kw.get('seconds', 0))}){verified}")
            # stream captures record their own history entry in the
            # streamer's end() — don't double-record it here.
            if getattr(task, "mode", None) != "stream":
                history.record({
                    "ts": time.time(),
                    "url": task.url,
                    "name": task.final_name or task.id,
                    "path": kw.get("path", ""),
                    "total": kw.get("total"),
                    "seconds": kw.get("seconds", 0),
                    "sha256": sha,
                })
                # this many connections actually worked for this host —
                # it becomes the remembered default for next time
                history.url_conns_remember(
                    task.url, getattr(task, "connections_used", 1))
        elif etype == "failed":
            r.status = "failed" if "canceled" not in str(kw.get("error", "")) else "cancelled"
            r.hist.clear()
            self.status.config(text=f"Failed: {task.final_name or task.id} ({kw.get('error')})")

    def _refresh(self, r):
        t = r.task
        ic = _glyph(r.name)
        if r.status == "downloading" and t:
            b = t.progress_bytes()
            total = t.total
            vals = [ic, r.name,
                    _human(total), _human(b),
                    f"{100 * b / total:.1f}%" if total else "?",
                    _human(r.speed()) + "/s" if r.speed() > 0 else "—",
                    _dur((total - b) / r.speed()) if total and b < total and r.speed() > 0 else "—",
                    "downloading", r.url]
        elif r.status in ("paused", "interrupted"):
            b = t.progress_bytes() if t else 0
            total = t.total if t else None
            vals = [ic, r.name, _human(total), _human(b),
                    f"{100 * b / total:.1f}%" if total else "?", "—", "—",
                    "interrupted" if r.status == "interrupted" else "paused", r.url]
        elif r.status == "done":
            vals = [ic, r.name, _human(t.total), _human(t.total), "100%", "—", "—",
                    "done ✓", r.url]
        elif r.status in ("failed", "cancelled"):
            vals = [ic, r.name, "", "", "", "—", "—",
                    "failed" if r.status == "failed" else "cancelled", r.url]
        elif r.status == "canceling":
            b = t.progress_bytes() if t else 0
            total = t.total if t else None
            vals = [ic, r.name, _human(total), _human(b),
                    f"{100 * b / total:.1f}%" if total else "?", "—", "—",
                    "canceling…", r.url]
        elif r.status == "streaming":
            b = t.progress_bytes() if t else 0
            total = t.total if t else None
            vals = [ic, r.name, _human(total) if total else "live", _human(b),
                    f"{100 * b / total:.1f}%" if total else "?",
                    _human(r.speed()) + "/s" if r.speed() > 0 else "—",
                    "—", "streaming", r.url]
        else:  # queued
            vals = [ic, r.name, "", "", "", "—", "—", "queued", r.url]
        self.tree.item(r.item, values=vals)
        # move finished/canceled rows to the bottom
        if r.status in ("done", "failed", "cancelled"):
            idx = self.tree.index(r.item)
            if idx != len(self.rows) - 1 and idx > 0:
                self.tree.move(r.item, "", len(self.rows) - 1)

    def _refresh_counts(self):
        n_act = sum(1 for r in self.rows if r.status == "downloading")
        n_que = sum(1 for r in self.rows if r.status == "queued")
        n_pas = sum(1 for r in self.rows if r.status in ("paused", "interrupted"))
        n_don = sum(1 for r in self.rows if r.status in ("done", "failed", "cancelled"))
        self.lbl_counts.config(
            text=f"{n_act} active · {n_que} queued · {n_pas} paused · {n_don} finished")
        sp = sum(r.speed() for r in self.rows if r.status == "downloading")
        self.lbl_speed.config(text=_human(sp) + "/s")


def main():
    from .. import tray as tray_mod
    root = tk.Tk()
    app = App(root)
    try:
        if tray_mod.TrayService.available():
            t = tray_mod.TrayService()
            if t.start():
                app.tray = t
    except Exception:
        pass  # tray is an optional enhancement; window-only is fine
    root.mainloop()
    if app.tray is not None:
        app.tray.stop()
