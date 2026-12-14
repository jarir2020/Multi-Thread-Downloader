"""Stream-capture jobs: the browser extension watches media playback on a
page and posts the stream's data to MTD's local bridge *while the browser
keeps playing* (it never pauses the page's own playback). MTD assembles:

- ``hls``   : the extension fetches the .m3u8 variant and every segment and
              POSTs them; MTD writes ``segments/`` plus a fixed local
              playlist and muxes to a single file with ffmpeg when
              available (otherwise the playlist + segments dir is kept).
- ``mse``   : chunks the page appends to its MediaSource (hooked in the
              page's MAIN world) are captured and POSTed in order; MTD
              writes one raw media file (may need remuxing to play).
- ``direct``: plain media URLs use the regular /download endpoint.

Every finished capture is SHA-256'd and recorded in the download history,
so captured streams show up in the History window like normal downloads.
"""

import os
import shutil
import subprocess
import threading
import time

from . import categories, state
from .history import record as history_record
from .task import sha256_file

_STREAMS = None            # lazily-created process-global store
_STREAMS_LOCK = threading.Lock()


def store():
    global _STREAMS
    with _STREAMS_LOCK:
        if _STREAMS is None:
            _STREAMS = StreamStore()
        return _STREAMS


class StreamTask:
    """Duck-typed Task so the GUI's Row model works unchanged."""

    def __init__(self, job_id, name, kind, save_dir, q=None, seg_ext=None):
        import queue as _q
        self.job_id = job_id
        self.kind = kind
        self.name = name
        self.url = self.id = f"stream://{job_id} ({kind})"
        self.q = q if q is not None else _q.Queue()
        self.token = job_id
        self.seg_ext = seg_ext or (".ts" if kind == "hls" else ".m4s")
        self.total = None                       # unknown until end()
        self.range_ok = True                    # live capture: no resume
        self.final_name = name                   # display; updated at end
        self.mode = "stream"
        self.error = None
        self.sha256 = None

        ext = ".ts" if kind == "hls" else ".m4s"
        self.save_dir = save_dir or categories.destination_for(name + ext, None)
        self.job_dir = os.path.join(state.workdir(), "streams", job_id)
        os.makedirs(self.job_dir, exist_ok=True)
        self.part = os.path.join(self.job_dir, "raw" + self.seg_ext)
        self._segdir = os.path.join(self.job_dir, "segments")
        if kind == "hls":
            os.makedirs(self._segdir, exist_ok=True)

        self._paused = threading.Event()
        self._stop = threading.Event()
        self._finished = threading.Event()
        self._last_prog = 0.0
        self._started_at = time.time()

    # --- Task duck-type ------------------------------------------------

    @property
    def connections_used(self):
        return 1

    def running(self):
        return not (self._finished.is_set() or self._stop.is_set())

    def progress_bytes(self):
        if self.kind == "hls" and os.path.isdir(self._segdir):
            return sum(os.path.getsize(os.path.join(self._segdir, f))
                       for f in os.listdir(self._segdir))
        try:
            return os.path.getsize(self.part)
        except OSError:
            return 0

    def connections_view(self):
        total = self.total or 0
        done = self.progress_bytes()
        st = ("canceled" if self._stop.is_set() else
              "done" if self._finished.is_set() else
              "paused" if self._paused.is_set() else "active")
        return [{"idx": 1, "start": 0, "end": total - 1 if total else 0,
                 "done": done, "span": total,
                 "pct": (100.0 * done / total) if total else 0.0,
                 "speed": 0.0, "state": st}]

    def merge_view(self):
        if self._finished.is_set():
            return {"state": "canceled" if self._stop.is_set() else "done",
                    "all_done": True, "dest": self.final_name or ""}
        if self.kind == "hls":
            return {"state": "pending", "all_done": False,
                    "dest": "muxing with ffmpeg on finish"}
        return {"state": "pending", "all_done": False, "dest": ""}

    def pause(self):
        """Pause a live capture: incoming chunks are dropped until resume
        (a live stream can't be buffered, so pausing loses that window)."""
        if not self._finished.is_set():
            self._paused.set()

    def resume(self):
        if not self._finished.is_set():
            self._paused.clear()

    def cancel(self):
        store().cancel(self.job_id)

    def _emit(self, etype, **kw):
        self.q.put((etype, self, kw))


class StreamStore:
    """In-flight stream jobs; every method is thread-safe (bridge threads
    call chunk()/playlist()/end() concurrently with the Tk main thread)."""

    def __init__(self):
        self._jobs = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------- start

    def start(self, job_id, name, kind, save_dir=None, q=None, seg_ext=None):
        with self._lock:
            t = self._jobs.get(job_id)
            if t is not None:
                return t
            t = StreamTask(job_id, name, kind, save_dir, q=q,
                           seg_ext=seg_ext)
            self._jobs[job_id] = t
            t._emit("start", total=None, mode="stream", range_ok=True,
                    final_name=t.name)
            return t

    def task(self, job_id):
        with self._lock:
            return self._jobs.get(job_id)

    # ------------------------------------------------------------- chunk

    def chunk(self, job_id, seq, data):
        """Append one chunk (raw bytes; the bridge decodes base64 first).
        Paused/finished/unknown jobs drop their chunks (returns False)."""
        with self._lock:
            t = self._jobs.get(job_id)
        if t is None or t._finished.is_set() or t._paused.is_set():
            return False
        if t.kind == "hls":
            with open(os.path.join(t._segdir, f"{seq:06d}{t.seg_ext}"),
                      "wb") as f:
                f.write(data)
        else:
            with open(t.part, "ab") as f:
                f.write(data)
        now = time.time()
        if now - t._last_prog >= 0.5:
            t._last_prog = now
            t._emit("progress", bytes=t.progress_bytes(), ts=now)
        return True

    def playlist(self, job_id, text):
        with self._lock:
            t = self._jobs.get(job_id)
        if t is None:
            return False
        with open(os.path.join(t.job_dir, "playlist.m3u8"), "w",
                  encoding="utf-8") as f:
            f.write(text)
        return True

    # --------------------------------------------------------------- end

    def end(self, job_id, ext=None):
        with self._lock:
            t = self._jobs.get(job_id)
            if t is None:
                return None
            if not t._finished.is_set():
                t._finished.set()
            else:
                return t.final_name
        try:
            final = (self._finalize_hls(t) if t.kind == "hls"
                     else self._finalize_raw(t, ext))
        except Exception as e:                       # noqa: BLE001
            t.error = str(e)
            t._emit("failed", error=str(e))
            self._gc(job_id)
            return None
        t.final_name = os.path.basename(final)
        t.total = t.progress_bytes()
        dur = time.time() - t._started_at
        t.sha256 = (sha256_file(final) if os.path.isfile(final) else None)
        t._emit("done", path=final, total=t.total, seconds=dur,
                sha256=t.sha256)
        history_record({
            "ts": time.time(), "url": t.url, "name": t.name,
            "path": final, "total": t.total, "seconds": dur,
            "sha256": t.sha256 or "",
        })
        self._gc(job_id)
        return final

    def cancel(self, job_id):
        with self._lock:
            t = self._jobs.get(job_id)
            if t is None:
                return
            t._stop.set()
            t._finished.set()
        t._emit("failed", error="canceled")
        self._gc(job_id)

    # --------------------------------------------------------- finalize

    def _finalize_hls(self, t):
        names = sorted(os.listdir(t._segdir))
        if not names:
            raise RuntimeError("no segments received")
        src = os.path.join(t.job_dir, "playlist.m3u8")
        lines = []
        if os.path.exists(src):
            with open(src, encoding="utf-8") as f:
                lines = f.read().splitlines()
        fixed, unused = [], list(names)
        for line in lines:
            s = line.strip()
            if s and not s.startswith("#"):
                # a segment URI: point it at the next local segment file
                fixed.append(os.path.basename(unused.pop(0))
                             if unused else "")
            elif s:
                fixed.append(s)
        if unused:                      # segments POSTed but not in playlist
            fixed.extend(unused)
        fixed_path = os.path.join(t.job_dir, "playlist.local.m3u8")
        with open(fixed_path, "w", encoding="utf-8") as f:
            f.write("\n".join(fixed) + "\n")

        os.makedirs(t.save_dir, exist_ok=True)
        out_path = os.path.join(t.save_dir, t.name + ".mp4")
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            r = subprocess.run(
                [ffmpeg, "-y", "-i", fixed_path, "-c", "copy",
                 out_path + ".mux"],
                capture_output=True, timeout=600)
            if r.returncode == 0 and os.path.exists(out_path + ".mux"):
                os.replace(out_path + ".mux", out_path)
                return out_path
        # no ffmpeg (or it failed): keep the raw playlist + segments
        kept = os.path.join(t.save_dir, t.name + ".m3u8-dir")
        os.makedirs(kept, exist_ok=True)
        shutil.move(t._segdir, kept + "/segments")
        shutil.move(fixed_path, kept + "/playlist.m3u8")
        return kept

    def _finalize_raw(self, t, ext):
        if not os.path.exists(t.part):
            raise RuntimeError("no data received")
        os.makedirs(t.save_dir, exist_ok=True)
        out = os.path.join(t.save_dir, t.name + (ext or t.seg_ext))
        shutil.move(t.part, out)
        return out

    # ----------------------------------------------------------- cleanup

    def _gc(self, job_id):
        with self._lock:
            self._jobs.pop(job_id, None)
        d = os.path.join(state.workdir(), "streams", job_id)
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
