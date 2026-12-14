"""Media (streaming-site) support via yt-dlp.

MTD stays stdlib-only; yt-dlp is an *optional external* binary. When a URL
points at a known media host and yt-dlp is on PATH (override: MTD_YTDLP),
the download is delegated to it: yt-dlp streams into the workdir (partial
files never touch your destination), and on completion the finished file is
moved into the destination folder — same contract as regular downloads.

Pause = terminate the process (yt-dlp keeps its .part, so the next run
resumes); cancel = terminate + delete the partial.
"""

import os
import queue
import re
import shutil
import subprocess
import threading
import time
import uuid

from . import state
from . import net

# Hosts that are video/audio streaming sites, not plain files.
_MEDIA_HOSTS = {
    "youtube.com", "youtu.be", "m.youtube.com", "music.youtube.com",
    "vimeo.com", "player.vimeo.com", "dailymotion.com", "dai.ly",
    "tiktok.com", "vm.tiktok.com", "t.co",
    "twitch.tv", "soundcloud.com", "snd.sc",
    "twitter.com", "x.com", "instagram.com", "fb.watch",
    "reddit.com", "redd.it", "nitter.net",
}

_PROG_RE = re.compile(
    r"^\[download\]\s+(?P<pct>\d+(?:\.\d+)?)% of (?:(?P<tild>~)\s*)?(?P<size>[\d.]+)(?P<unit>[KMGT]?i?B)"
    r"(?:\s+at\s+(?P<spd>[\d.]+)\s?(?P<sunit>[KMGT]?i?B?)/s)?(?:\s+eta\s+(?P<eta>[\d:]+))?",
    re.IGNORECASE)
_UNITS = {"": 1,
          "K": 1024, "KB": 1024, "KIB": 1024,
          "M": 1024 ** 2, "MB": 1024 ** 2, "MIB": 1024 ** 2,
          "G": 1024 ** 3, "GB": 1024 ** 3, "GIB": 1024 ** 3,
          "T": 1024 ** 4, "TB": 1024 ** 4, "TIB": 1024 ** 4}


def _ytdlp_cmd():
    exe = os.environ.get("MTD_YTDLP") or shutil.which("yt-dlp")
    if exe and os.path.exists(exe):
        return [exe]
    return None


def available():
    return _ytdlp_cmd() is not None


def is_media_url(url):
    m = re.match(r"https?://([^/]+)", url or "")
    if not m:
        return False
    host = m.group(1).lower().split(":")[0]
    return any(host == h or host.endswith("." + h) for h in _MEDIA_HOSTS)


def parse_progress(line):
    """Parse a --newline progress line; None when the line is not progress."""
    m = _PROG_RE.match(line)
    if not m:
        return None
    d = m.groupdict()
    mult = _UNITS.get((d["unit"] or "").upper()) or 1
    return {
        "pct": float(d["pct"]),
        "total": int(float(d["size"]) * mult) if not d.get("tild") else
                 None,            # "~" = estimate; keep last known total
        "estimated": bool(d.get("tild")),
        "speed": (float(d["spd"]) * _UNITS.get((d["sunit"] or "").upper())
                   if d.get("spd") else 0.0),
        "eta": d.get("eta"),
    }


def _sanitize(title, maxlen=120):
    title = re.sub(r"[<>:""/\\|?*\x00-\x1f]", "_", title).strip(" .")
    return (title[:maxlen] or "video").strip()


class MediaTask:
    """Task-like object driving a yt-dlp download (duck-typed for the UI)."""

    def __init__(self, url, save_dir, n=8, single=False, force_new=False,
                 q=None, limit_kbps=0, name_hint=None):
        self.url = url
        self.id = url
        self.save_dir = os.path.abspath(save_dir)
        self.n = max(1, int(n))
        self.single = single
        self.force_new = force_new
        self.q = q if q is not None else queue.Queue()
        self.token = uuid.uuid4().hex
        self.limit_kbps = int(limit_kbps or 0)
        self.name_hint = name_hint

        self.total = None
        self.range_ok = True          # resume handled by yt-dlp's .part
        self.parallel_supported = None
        self.final_name = None
        self.mode = "media"
        self.offsets = []
        self.slice_stats = [{"bytes": 0, "base": 0, "t": time.time(),
                             "speed": 0.0}]
        self.state = None
        self._resuming = False

        self.error = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._finished = threading.Event()
        self._proc = None
        self._started_at = None
        self._done_bytes = 0
        self._merging = False

    # ---------- events (same shapes Task emits) ----------

    def _emit(self, etype, **kw):
        self.q.put((etype, self, kw))

    def progress_bytes(self):
        return self._done_bytes

    @property
    def connections_used(self):
        return 1

    def connections_view(self):
        st = self.slice_stats[0]
        total = self.total or 0
        done = self._done_bytes
        return [{
            "idx": 1, "start": 0, "end": total - 1 if total else 0,
            "done": done, "span": total,
            "pct": (100.0 * done / total) if total else 0.0,
            "speed": st["speed"],
            "state": ("done" if self._finished.is_set() and not self._stop.is_set()
                      else "canceled" if self._stop.is_set()
                      else "paused" if self._paused.is_set()
                      else "active" if self._started_at else "waiting"),
        }]

    def merge_view(self):
        if self._finished.is_set():
            return {"state": "canceled" if self._stop.is_set() else "done",
                    "all_done": True, "dest": self.final_name or ""}
        return {"state": "merging" if self._merging else "pending",
                "all_done": self._merging, "dest": self.final_name or ""}

    # ---------- control ----------

    def running(self):
        return not (self._stop.is_set() or self._finished.is_set()
                    or self._paused.is_set())

    def pause(self):
        self._paused.set()
        if self._proc:
            self._proc.terminate()

    def resume(self):
        self._paused.clear()

    def cancel(self):
        self._stop.set()
        self.pause()
        self._cleanup_partial()

    def _cleanup_partial(self):
        wd = state.workdir()
        for p in glob_parts(wd, self.token):
            try:
                os.remove(p)
            except OSError:
                pass

    # ---------- yt-dlp command building ----------

    def _probe(self):
        """Get title + extension without downloading (--simulate)."""
        cmd = _ytdlp_cmd() + ["--simulate", "--print", "%(title)s",
                              "--print", "%(ext)s", self.url]
        out = subprocess.run(cmd, capture_output=True, text=True,
                             timeout=120)
        if out.returncode != 0:
            raise RuntimeError((out.stderr or "yt-dlp probe failed").strip()[:300])
        lines = [l for l in out.stdout.splitlines() if l.strip()]
        title = lines[0] if lines else self.url.rsplit("/", 1)[-1]
        ext = lines[1].lower() if len(lines) > 1 and lines[1] else "mp4"
        return _sanitize(title), ext

    def _build_download_cmd(self, part_pattern):
        cmd = _ytdlp_cmd() + [
            "-f", "bv*+ba/b",
            "--newline",
            "-o", part_pattern,
            self.url,
        ]
        if self.limit_kbps:
            cmd += ["--limit-rate", f"{self.limit_kbps}K"]
        if net.get_proxy():
            cmd += ["--proxy", net.get_proxy()]
        return cmd

    # ---------- run ----------

    def start(self):
        if not available():
            self.error = "yt-dlp not found — install it to download media links"
            self._emit("failed", error=self.error)
            return False
        if self._stop.is_set():
            return False
        os.makedirs(self.save_dir, exist_ok=True)
        self._started_at = time.time()
        try:
            title, ext = self._probe()
        except Exception as e:
            self.error = str(e)
            self._emit("failed", error=self.error)
            return False
        self._base, self._ext = title, ext
        self.final_name = self._dedup_name(f"{title}.{ext}")
        self._emit("start", total=None, mode="media", n=1,
                   final_name=self.final_name)

        wd = state.workdir()
        os.makedirs(wd, exist_ok=True)
        part_pattern = os.path.join(wd, f"{self.token}.%(ext)s")

        while True:
            if self._stop.is_set():
                self._cleanup_partial()
                self._finished.set()
                self._emit("failed", error="canceled")
                return False
            if self._paused.is_set():
                self._paused.wait()      # block until resume()
            if self._stop.is_set():
                self._cleanup_partial()
                self._finished.set()
                self._emit("failed", error="canceled")
                return False
            proc = subprocess.Popen(
                self._build_download_cmd(part_pattern),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1)
            self._proc = proc
            stopped_mid_run = False
            for line in proc.stdout:
                self._on_line(line)
                if self._stop.is_set() or self._paused.is_set():
                    stopped_mid_run = True
                    proc.terminate()
                    break
            self._proc = None
            proc.wait()
            killed_by_us = proc.returncode < 0 and (
                self._stop.is_set() or self._paused.is_set())
            if stopped_mid_run or killed_by_us:
                continue            # loop back: pause blocks / stop cleans up
            if proc.returncode != 0:
                self.error = f"yt-dlp exited with code {proc.returncode}"
                self._finished.set()
                self._emit("failed", error=self.error)
                return False
            break                   # download (+ffmpeg post-process) finished

        if self._stop.is_set():
            self._cleanup_partial()
            self._finished.set()
            self._emit("failed", error="canceled")
            return False
        moved = self._move_result(part_pattern)
        if moved is None:
            self.error = "yt-dlp finished but no output file found"
            self._finished.set()
            self._emit("failed", error=self.error)
            return False
        self._done_bytes = os.path.getsize(moved)
        self._finished.set()
        self._emit("done", path=moved, total=self._done_bytes,
                   seconds=time.time() - self._started_at)
        return True

    def _on_line(self, line):
        p = parse_progress(line)
        if p:
            if p["total"]:
                self.total = p["total"]
            self._done_bytes = int((p["pct"] / 100.0) * (self.total or 0))
            if p["speed"]:
                self.slice_stats[0]["speed"] = p["speed"]
            self._emit("progress", ts=time.time(), bytes=self._done_bytes)
        elif line.startswith("[download] Destination:"):
            pass
        elif "Merging formats" in line or "ExtractAudio" in line:
            self._merging = True
        elif line.strip().startswith("ERROR:"):
            self.error = line.strip()[:300]

    def _move_result(self, part_pattern):
        """Locate yt-dlp's output in the workdir and move it to the
        destination (destination never holds partials)."""
        wd = state.workdir()
        base = os.path.splitext(part_pattern)[0]
        cands = []
        for name in os.listdir(wd):
            p = os.path.join(wd, name)
            if name.startswith(self.token + ".") and not name.endswith(".part"):
                cands.append((name, p))
        if not cands:
            return None
        # largest candidate wins (merged result > raw part)
        _, final_wd = max(cands, key=lambda c: os.path.getsize(c[1]))
        real_ext = os.path.splitext(final_wd)[1]
        if real_ext and real_ext != "." + self._ext:
            self._ext = real_ext.lstrip(".")
            self.final_name = self._dedup_name(f"{self._base}.{self._ext}")
        dest = os.path.join(self.save_dir, self.final_name)
        shutil.move(final_wd, dest)
        self._cleanup_partial()
        return dest

    def _dedup_name(self, name):
        d = self.save_dir
        if not os.path.exists(os.path.join(d, name)):
            return name
        base, ext = os.path.splitext(name)
        i = 1
        while os.path.exists(os.path.join(d, f"{base} ({i}){ext}")):
            i += 1
        return f"{base} ({i}){ext}"


def glob_parts(workdir, token):
    """Any partials yt-dlp left for this token."""
    import glob
    try:
        return glob.glob(os.path.join(workdir, token + ".*.part")) + \
               glob.glob(os.path.join(workdir, token + ".part"))
    except OSError:
        return []
