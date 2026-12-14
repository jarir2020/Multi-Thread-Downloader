"""Tkinter GUI: download table, add-URL dialog, pause/resume/cancel, queue."""

import os
import queue
import threading
import time
import tkinter as tk
from collections import deque
from tkinter import filedialog, font, ttk

from ..engine import Task, history
from ..engine import bandwidth
from ..engine.state import find_by_url, scan_resumable

MAX_ACTIVE = 3
HIST = 3.0  # seconds of history kept for speed/ETA
POLL_MS = 250

COLS = ("name", "size", "done", "pct", "speed", "eta", "status")
HDR = {"name": "Name", "size": "Size", "done": "Done", "pct": "%",
       "speed": "Speed", "eta": "ETA", "status": "Status", "url": "URL"}
# Columns are always fitted to the window width (Tk Treeview otherwise
# squishes every column proportionally and clips the header text).
COL_WEIGHTS = {"name": 20, "size": 7, "done": 7, "pct": 5, "speed": 8,
               "eta": 7, "status": 11, "url": 25}
COL_MINS = {"name": 80, "size": 60, "done": 60, "pct": 50, "speed": 64,
            "eta": 56, "status": 90, "url": 120}
COL_SAMPLES = {"name": "100MB.zip", "size": "100 MB", "done": "18.5 MB",
               "pct": "100.0%", "speed": "99.9 MB/s", "eta": "0:00:00",
               "status": "interrupted", "url": "https://example.com/file.zip"}
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), "Downloads")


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

        root.title("Multi-Thread Downloader")
        # Apply the persisted global bandwidth cap before any download starts.
        bandwidth.set_global_limit_kbps(bandwidth.load_persisted(), persist=False)
        self._configure_metrics()
        self._build_ui()
        self._apply_geometry()
        self._scan_resumable()
        root.after(POLL_MS, self._poll)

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
                f_hdr.measure(HDR[c]) + pad_h,
                f_def.measure(COL_SAMPLES[c]) + pad_h,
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
        ttk.Button(self._top_btns, text="＋ Add URLs…", command=self._add_dialog).pack(side="left")
        ttk.Button(self._top_btns, text="Pause All", command=self._pause_all).pack(
            side="left", padx=(8, 0))
        ttk.Button(self._top_btns, text="Resume All", command=self._resume_all).pack(
            side="left", padx=(8, 0))
        ttk.Button(self._top_btns, text="History…",
                   command=self._history_window).pack(side="left", padx=(8, 0))
        ttk.Button(self._top_btns, text="Settings…",
                   command=self._settings_dialog).pack(side="left", padx=(8, 0))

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

        self._reflow_top(stacked=False)
        self._top.bind("<Configure>", lambda e: e.width > 1 and self._on_top_configure(e.width))

        # Pack fixed bottom bars BEFORE the expandable body so shrinking the
        # window never clips the action buttons or status bar off the bottom.
        self.status = ttk.Label(self.root, text="Ready", anchor="w", justify="left")
        self.status.pack(side="bottom", fill="x", padx=8, pady=(0, 8))
        self.status.bind("<Configure>", self._on_status_configure)

        self._row2 = ttk.Frame(self.root, padding=8)
        self._row2.pack(side="bottom", fill="x")
        for txt, cmd in (("Pause", self._pause_sel), ("Resume", self._resume_sel),
                         ("Cancel", self._cancel_sel)):
            ttk.Button(self._row2, text=txt, command=cmd).pack(side="left", padx=(0, 8))
        ttk.Button(self._row2, text="Connections…",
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
        self.menu.add_separator()
        self.menu.add_command(label="View connections…",
                              command=self._connections_window)
        self.menu.add_command(label="Open file", command=self._open_selected)
        self.menu.add_command(label="Open folder",
                              command=self._open_folder_selected)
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
        d.grab_set()

        def add():
            out = save_dir.get().strip() or DEFAULT_DIR
            lim = limit.get().strip()
            try:
                lim_kbps = int(lim) if lim else 0
            except ValueError:
                lim_kbps = 0
            if self._enqueue(txt, out, conns.get(), lim_kbps):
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

        conns = tk.IntVar(value=8)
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
            r.name, _human(total), _human(b),
            f"{100 * b / total:.1f}%" if total else "?",
            "—", "—", status, url))
        r.status = status
        self.rows.append(r)
        return r

    def _add_urls(self, urls, out_dir, n=8, limit_kbps=0):
        """Add URL(s) to the table: dedupe against existing rows, adopt any
        interrupted work found in the workdir. Returns (added, resumed, skipped)."""
        os.makedirs(out_dir, exist_ok=True)
        known = {r.url for r in self.rows}
        added = resumed = skipped = 0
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
                self._add_row(u, Task(u, out_dir, n=n, q=self.q,
                                      limit_kbps=limit_kbps), "queued")
                added += 1
        return added, resumed, skipped

    def _enqueue(self, txt, out_dir, n, limit_kbps=0):
        urls = [u.strip() for u in txt.get("1.0", "end").splitlines() if u.strip()]
        if not urls:
            return False
        added, resumed, skipped = self._add_urls(urls, out_dir, n, limit_kbps)
        msgs = []
        if added:
            msgs.append(f"added {added}")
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
            r.status = "downloading"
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

        mode_txt = (f"{task.connections_used} parallel connection(s)"
                    if task.mode == "segments" else "single connection")
        range_txt = ("range/resume: yes" if task.range_ok
                     else "range/resume: NO — restarts from 0 if interrupted")
        parallel_txt = ""
        if task.parallel_supported is False and task.mode == "single":
            parallel_txt = "   ·   server rejected parallel ranges"
        note = ttk.Label(f, text=f"{mode_txt}   ·   {range_txt}{parallel_txt}", anchor="w")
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
            mode_txt = (f"{task.connections_used} parallel connection(s)"
                        if task.mode == "segments" else "single connection")
            range_txt = ("range/resume: yes" if task.range_ok
                         else "range/resume: NO — restarts from 0 if interrupted")
            parallel_txt = ("   ·   server rejected parallel ranges"
                            if task.parallel_supported is False and task.mode == "single"
                            else "")
            note.config(text=f"{mode_txt}   ·   {range_txt}{parallel_txt}")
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
            merge_lbl.config(text={
                "pending": f"Combine & move: waiting for all connections → "
                           f"{mv['dest'] or '…'}",
                "merging": f"Combine & move: assembling final file → {mv['dest']} …",
                "done": f"Combine & move: complete ✓  →  {dest}",
                "canceled": "Combine & move: canceled",
            }[mv["state"]])
            w.after(500, refresh)

        refresh()
        return w

    # ---------- settings ----------

    def _settings_dialog(self):
        d = tk.Toplevel(self.root)
        d.title("Settings")
        d.transient(self.root)
        d.grab_set()
        f = ttk.Frame(d, padding=14)
        f.pack(fill="both", expand=True)

        cur = bandwidth.get_global_limit_kbps()
        glbl = tk.StringVar(value=str(cur) if cur else "")
        ttk.Label(f, text="Global bandwidth limit (KB/s):").pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(anchor="w", pady=(4, 6))
        ttk.Entry(row, textvariable=glbl, width=10).pack(side="left")
        ttk.Label(row, text="blank = unlimited (applies to all downloads at once)").pack(
            side="left", padx=(8, 0))

        def save():
            raw = glbl.get().strip()
            try:
                kbps = int(raw) if raw else 0
            except ValueError:
                kbps = cur
            bandwidth.set_global_limit_kbps(kbps)
            self.lbl_global.config(
                text=("unlimited" if kbps == 0 else f"{kbps} KB/s"))
            self.status.config(
                text=("Global bandwidth limit set to unlimited" if kbps == 0
                      else f"Global bandwidth limit set to {kbps} KB/s"))
            d.destroy()

        ttk.Button(d, text="Save", command=save).pack(
            side="bottom", fill="x", padx=14, pady=(0, 12))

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

        cols = ("date", "name", "size", "dur", "avg", "path")
        tv = ttk.Treeview(outer, columns=cols, show="headings", height=14)
        for c, txt, wdt, st in (("date", "Date", 130, False), ("name", "Name", 220, True),
                                 ("size", "Size", 70, False), ("dur", "Time", 70, False),
                                 ("avg", "Avg speed", 90, False), ("path", "Saved to", 300, True)):
            tv.heading(c, text=txt)
            tv.column(c, width=wdt, anchor="w", stretch=st)
        vsb = ttk.Scrollbar(outer, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=vsb.set)
        tv.pack(side="left", fill="both", expand=True, pady=(6, 0))
        vsb.pack(side="left", fill="y", pady=(6, 0))
        w.tv, w.q = tv, q
        self._history_fill(w)
        tv.bind("<Double-1>", lambda e: self._history_open(w, True))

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
            tv.insert("", "end", values=(
                self._fmt_ts(rec.get("ts")), rec.get("name", ""),
                _human(total), _dur(secs), avg, rec.get("path", "")))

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
        added, resumed, skipped = self._add_urls([url], out)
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

    def _poll(self):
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
        self.root.after(POLL_MS, self._poll)

    def _on_event(self, etype, task, kw):
        r = next((x for x in self.rows if x.task is task), None)
        if r is None:
            return
        if etype == "start":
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
            self.status.config(text=f"Done: {kw['path']} "
                                    f"({_human(kw.get('total'))} in {_dur(kw.get('seconds', 0))})")
            history.record({
                "ts": time.time(),
                "url": task.url,
                "name": task.final_name or task.id,
                "path": kw.get("path", ""),
                "total": kw.get("total"),
                "seconds": kw.get("seconds", 0),
            })
        elif etype == "failed":
            r.status = "failed" if "canceled" not in str(kw.get("error", "")) else "cancelled"
            r.hist.clear()
            self.status.config(text=f"Failed: {task.final_name or task.id} ({kw.get('error')})")

    def _refresh(self, r):
        t = r.task
        if r.status == "downloading" and t:
            b = t.progress_bytes()
            total = t.total
            vals = [r.name,
                    _human(total), _human(b),
                    f"{100 * b / total:.1f}%" if total else "?",
                    _human(r.speed()) + "/s" if r.speed() > 0 else "—",
                    _dur((total - b) / r.speed()) if total and b < total and r.speed() > 0 else "—",
                    "downloading", r.url]
        elif r.status in ("paused", "interrupted"):
            b = t.progress_bytes() if t else 0
            total = t.total if t else None
            vals = [r.name, _human(total), _human(b),
                    f"{100 * b / total:.1f}%" if total else "?", "—", "—",
                    "interrupted" if r.status == "interrupted" else "paused", r.url]
        elif r.status == "done":
            vals = [r.name, _human(t.total), _human(t.total), "100%", "—", "—",
                    "done ✓", r.url]
        elif r.status in ("failed", "cancelled"):
            vals = [r.name, "", "", "", "—", "—",
                    "failed" if r.status == "failed" else "cancelled", r.url]
        elif r.status == "canceling":
            b = t.progress_bytes() if t else 0
            total = t.total if t else None
            vals = [r.name, _human(total), _human(b),
                    f"{100 * b / total:.1f}%" if total else "?", "—", "—",
                    "canceling…", r.url]
        else:  # queued
            vals = [r.name, "", "", "", "—", "—", "queued", r.url]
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
    root = tk.Tk()
    App(root)
    root.mainloop()
