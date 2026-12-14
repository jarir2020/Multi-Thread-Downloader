"""M1 smoke-test CLI:  python -m mt.cli URL... [-o DIR] [-n N] [--single] [--force-new]

Ctrl-C once = graceful pause (state persisted, re-run same command resumes).
Ctrl-C twice = hard abort.
"""

import argparse
import os
import sys
import time

from .engine import Task, DownloadError, history
from .engine import bandwidth

HOME_DL = os.path.join(os.path.expanduser("~"), "Downloads")


def human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


def fmt_dur(s):
    s = int(s)
    return f"{s // 60:02d}:{s % 60:02d}"


class Line:
    """Renders one live progress line for a task from its event queue."""

    def __init__(self, task):
        self.task = task
        self.last = []  # (ts, bytes)
        self.speed = 0.0
        self.paused_at = None
        self.result = None

    def tick(self):
        task = self.task
        while True:
            try:
                etype, _, kw = task.q.get_nowait()
            except Exception:
                break
            if etype == "progress":
                self.last.append((kw["ts"], kw["bytes"]))
                self.last = [x for x in self.last if kw["ts"] - x[0] <= 5]
                if len(self.last) >= 2:
                    a, b = self.last[0], self.last[-1]
                    dt = b[0] - a[0]
                    if dt > 0:
                        self.speed = (b[1] - a[1]) / dt
                self.paused_at = None
            elif etype == "paused":
                self.paused_at = kw.get("ts") or time.time()
            elif etype == "done":
                task_total, secs = kw.get("total"), kw.get("seconds")
                avg = (task_total or 0) / secs if secs else 0
                sha = kw.get("sha256") or task.sha256 or ""
                sha_note = ""
                if sha:
                    verified = (not task.sha256_expected) or \
                        (sha.lower() == task.sha256_expected)
                    sha_note = f"  sha256 {sha[:16]}… {'✓ verified' if verified else '✗ MISMATCH'}"
                print(
                    f"\n  done  {task.final_name}  ({human(task_total)} in {fmt_dur(secs)}, "
                    f"avg {human(avg)}/s)  ->  {kw['path']}{sha_note}"
                )
                self.result = True
                return True
            elif etype == "failed":
                print(f"\n  failed  {task.id}  ({kw.get('error')})")
                self.result = False
                return False
        task_bytes = task.progress_bytes()
        total = task.total
        pct = f"{100 * task_bytes / total:5.1f}%" if total else "   ?  "
        eta = ""
        if total and self.speed > 0:
            eta = f" eta {fmt_dur((total - task_bytes) / self.speed)}"
        state = "PAUSED" if self.paused_at else ("waiting" if task_bytes == 0 else "downloading")
        name = task.final_name or task.id.split("/")[-1]
        sys.stderr.write(
            f"\r  {state:<9} {name:<28.28} {human(task_bytes)}/{human(total) if total else '?'} "
            f"[{pct}] {human(self.speed)}/s{eta}   "
        )
        sys.stderr.flush()
        return None  # keep ticking


def download(task, ctrl):
    """Run one task in a thread; pump its queue on stderr until it settles.

    Returns 'done' | 'failed' | 'paused'.
    """
    import threading

    t = threading.Thread(target=task.start, daemon=True)
    t.start()
    line = Line(task)
    did_pause = False
    while True:
        if ctrl[0] >= 2:
            task.cancel()
            t.join()
            return "failed"
        if ctrl[0] == 1 and not did_pause:
            task.pause()  # workers stop at the next chunk boundary, state persists
            did_pause = True
        r = line.tick()
        if r is True:
            return "done"
        if r is False:
            return "failed"
        if not t.is_alive() and not did_pause:
            line.tick()  # drain queued events
            return "done" if line.result is True else "failed"
        if did_pause:
            time.sleep(0.5)  # let workers reach the pause point
            return "paused"
        time.sleep(0.25)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mt", description="multi-thread downloader v0.1")
    ap.add_argument("urls", nargs="+")
    ap.add_argument("-o", "--out", default=HOME_DL, help=f"save dir (default: {HOME_DL})")
    ap.add_argument("-n", "--connections", type=int, default=8, help="connections (default 8)")
    ap.add_argument("--single", action="store_true", help="force single connection")
    ap.add_argument("--force-new", action="store_true", help="never resume, new filename")
    ap.add_argument("--limit-kbps", type=int, default=0,
                    help="per-download speed limit in KB/s (0 = unlimited)")
    ap.add_argument("--global-kbps", type=int, default=0,
                    help="global bandwidth limit across all downloads in KB/s "
                         "(0 = unlimited)")
    ap.add_argument("--proxy", default="",
                    help="proxy for all requests, e.g. http://127.0.0.1:10808")
    ap.add_argument("--sha256", default="",
                    help="expected SHA-256 (hex) to verify the download "
                         "(single URL only)")
    args = ap.parse_args(argv)

    if args.sha256 and len(args.urls) > 1:
        sys.stderr.write("error: --sha256 is only supported with a single URL\n")
        sys.exit(2)

    ctrl = [0]  # Ctrl-C count
    import signal

    def on_sigint(signum, frame):
        ctrl[0] += 1
        if ctrl[0] == 1:
            sys.stderr.write("\n  paused — re-run the same command to resume (Ctrl-C again to abort)\n")
        else:
            sys.stderr.write("\n  aborting\n")

    signal.signal(signal.SIGINT, on_sigint)

    os.makedirs(args.out, exist_ok=True)
    if args.global_kbps:
        bandwidth.set_global_limit_kbps(args.global_kbps, persist=False)
    if args.proxy:
        from .engine import net as _net
        _net.set_proxy(args.proxy)
    all_ok = True
    for url in args.urls:
        # a remembered connection count for this host (from a previous
        # successful run) beats the default — unless -n/--single was given
        n = args.connections
        if not args.single and n == 8:
            rc = history.url_conns_recall(url)
            if rc:
                sys.stderr.write(
                    f"using remembered {rc} connections for this host\n")
                n = rc
        task = Task(url, args.out, n=n,
                    single=args.single, force_new=args.force_new,
                    limit_kbps=args.limit_kbps,
                    sha256_expected=args.sha256 or None)
        sys.stderr.write(f"-> {url}\n")
        try:
            res = download(task, ctrl)
        except DownloadError as e:
            print(f"\n  failed  {url}  ({e})")
            res = "failed"
        if res == "done" and not args.single:
            # this many connections actually worked — remember for next time
            history.url_conns_remember(
                url, getattr(task, "connections_used", n))
        if ctrl[0] >= 2:
            break
        if res == "paused":
            print(f"paused  {task.final_name or url} — re-run the same command to resume.")
            return 0
        all_ok = all_ok and (res == "done")
    if ctrl[0] == 1:
        print("paused — re-run the same command to resume.")
        return 0
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
