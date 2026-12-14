"""DownloadTask: probe, slice, worker pool, pause/resume/cancel, persistence."""

import hashlib
import http.client
import os
import shutil
import threading
import time
import uuid
import queue as _queue

from . import net, slices, state
from . import bandwidth
from .pacer import Pacer


def sha256_file(path):
    """Streaming SHA-256 of a file (hex digest)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Task:
    def __init__(self, url, save_dir, n=8, single=False, force_new=False,
                 q=None, limit_kbps=0, name_hint=None, sha256_expected=None):
        self.url = url
        self.name_hint = name_hint
        self.sha256_expected = (sha256_expected or "").strip().lower() or None
        self.sha256 = None                    # computed digest, filled at finish
        self.save_dir = os.path.abspath(save_dir)
        self.n = max(1, int(n))
        self.single = single
        self.force_new = force_new
        self.q = q if q is not None else _queue.Queue()
        self.id = url
        self.token = uuid.uuid4().hex   # keys the workdir part + sidecar
        self.limit_kbps = int(limit_kbps or 0)
        self.pacer = Pacer(self.limit_kbps * 1024)  # KB/s -> bytes/s

        self.final_url = url
        self.total = None
        self.range_ok = False
        self.final_name = None
        self.mode = "segments"

        self.offsets = [0] * self.n      # per-slice done offsets
        self._single_off = 0
        self._dirty = 0

        self._stop = threading.Event()
        self._paused = threading.Event()
        self._finished = threading.Event()
        self._all_done = threading.Event()
        self._done_slices = 0
        self._lock = threading.Lock()
        self._threads = []
        self._saver = None
        self._retries = 0
        self.error = None
        self.state = None
        self._resuming = False
        self.parallel_supported = None   # set by _detect_mode after the probe
        self.slice_stats = []           # per-connection progress, for the UI
        self._part = None
        self._fd = None
        self._started_at = None

    # ---------- events ----------

    def _emit(self, etype, **kw):
        self.q.put((etype, self, kw))

    def progress_bytes(self):
        if self.mode == "single":
            return self._single_off
        return sum(max(o - s, 0) for o, (s, e) in
                   zip(self.offsets, slices.compute_slices(self.total or 0, self.n))
                   if o > s)

    # ---------- per-connection view (for the Connections window) ----------

    @property
    def connections_used(self):
        return self.n if self.mode == "segments" else 1

    def _conn_state(self, done, end):
        if done > end:
            return "done"
        if self._stop.is_set():
            return "canceled"
        if self._paused.is_set():
            return "paused"
        return "active" if self._started_at else "waiting"

    def connections_view(self):
        """One entry per active connection plus its byte range, progress and
        current speed; a single entry when running single-stream."""
        out = []
        if self.mode == "segments" and self.total:
            for i, (s, e) in enumerate(slices.compute_slices(self.total, self.n)):
                st = self.slice_stats[i] if i < len(self.slice_stats) else {}
                span = e - s + 1
                done = max(self.offsets[i] - s, 0) if i < len(self.offsets) else 0
                out.append({
                    "idx": i + 1, "start": s, "end": e, "done": done, "span": span,
                    "pct": (100.0 * done / span) if span else 0.0,
                    "speed": st.get("speed", 0.0),
                    "state": self._conn_state(self.offsets[i], e)
                              if i < len(self.offsets) else "waiting",
                })
            return out
        # single stream (or not probed yet): one logical connection
        total = self.total or 0
        done = self._single_off
        st = self.slice_stats[0] if self.slice_stats else {}
        out.append({
            "idx": 1, "start": 0, "end": total - 1 if total else 0, "done": done,
            "span": total, "pct": (100.0 * done / total) if total else 0.0,
            "speed": st.get("speed", 0.0),
            "state": self._conn_state(done, total - 1) if total else "waiting",
        })
        return out

    def merge_view(self):
        """State of the final combine-&-move step into the destination folder."""
        if self.mode == "segments" and self.total:
            all_done = all(o > e for o, (s, e) in
                           zip(self.offsets, slices.compute_slices(self.total, self.n)))
        else:
            all_done = (self.total is not None and self._single_off >= self.total) \
                or self._all_done.is_set()
        if self._finished.is_set():
            state = "canceled" if self._stop.is_set() else "done"
        elif all_done:
            state = "merging"
        else:
            state = "pending"
        return {"state": state, "all_done": all_done,
                "dest": self.final_name or ""}

    # ---------- control ----------

    def running(self):
        """True while a worker set may still be moving (not done/failed/canceled,
        and not blocked on pause)."""
        return not self._finished.is_set() and not self._stop.is_set() \
            and not self._paused.is_set()

    def pause(self):
        with self._lock:
            if self._finished.is_set() or self._stop.is_set():
                return
            self._persist()
            self._paused.set()
        self._emit("paused")

    def resume(self):
        with self._lock:
            if self._finished.is_set() or self._stop.is_set():
                return
            self._paused.clear()
        self._emit("resumed")

    def cancel(self):
        self._stop.set()
        self._paused.clear()

    # ---------- main flow ----------

    @classmethod
    def adopt(cls, sidecar_path, q=None, n=None):
        """Build a Task from a persisted sidecar, ready to start() without
        re-probing (used for startup resume of interrupted downloads)."""
        st = state.load_state(sidecar_path)
        if not st or not st.get("url"):
            return None
        save_dir = st.get("save_dir") or os.path.dirname(os.path.abspath(sidecar_path))
        t = cls(st["url"], save_dir, n=n or st.get("n", 8), q=q)
        t._adopt_state(st)
        t.final_url = st.get("final_url") or st["url"]
        t._resuming = True
        return t

    def start(self):
        """Blocking: run the task to done/failed/canceled. Returns True on done."""
        try:
            return self._run()
        except net.DownloadError as e:
            self.error = str(e)
            self._emit("failed", error=self.error)
            return False

    def _run(self):
        os.makedirs(self.save_dir, exist_ok=True)
        if self._resuming:
            # State was adopted from a sidecar; trust it and skip the probe.
            # Workers will reopen RangeStreams from the saved offsets.
            pass
        else:
            pr = net.probe(self.url)
            self.final_url = pr.url
            self.total, self.range_ok = pr.total, pr.range_ok
            self._detect_mode()

            resume_st = None
            if not self.force_new:
                _, st = state.find_by_url(self.url)
                resume_st = st
            if resume_st is not None:
                self._adopt_state(resume_st)
            else:
                self._init_state()

        if self._stop.is_set():
            return self._cleanup_canceled()
        self._started_at = time.time()
        self._emit("start", total=self.total, mode=self.mode,
                    n=self.n, final_name=self.final_name)

        self._saver = threading.Thread(target=self._save_loop, daemon=True)
        self._saver.start()
        if self.mode == "segments":
            for i, (s, e) in enumerate(slices.compute_slices(self.total, self.n)):
                t = threading.Thread(target=self._worker, args=(i, s, e), daemon=True)
                self._threads.append(t)
                t.start()
        else:
            t = threading.Thread(target=self._single_worker, daemon=True)
            self._threads.append(t)
            t.start()
        for t in self._threads:
            t.join()
        self._saver.join(timeout=10)
        self._finished.set()

        if self._stop.is_set():
            return self._cleanup_canceled()
        if self.error:
            self._emit("failed", error=self.error)
            return False
        return self._finish()

    def _detect_mode(self):
        """Decide multi-connection vs single by checking the server actually
        honours concurrent ranged GETs. Single is forced when the user asked,
        the server lacks Range, size is unknown, or parallel ranges are rejected."""
        if self.single:
            self.parallel_supported = False
        elif self.range_ok and self.total is not None:
            self.parallel_supported = net.parallel_ok(self.final_url, self.total, self.n)
        else:
            self.parallel_supported = False

    def _init_state(self):
        name = state.pick_final_name(self.url, self.save_dir,
                                     preferred=self.name_hint)
        self.final_name = name
        use_single = (self.single or not self.range_ok or self.total is None
                      or not self.parallel_supported)
        self.mode = "single" if use_single else "segments"
        self.state = state.new_state(self.url, self.final_url, self.total,
                                     self.range_ok, self.final_name,
                                     self.n if self.mode == "segments" else 1,
                                     self.mode, self.token, self.save_dir)
        self.offsets = [0] * len(self.state["resume"])
        self._new_slice_stats()
        self._open_part(fresh=True)

    def _new_slice_stats(self):
        cnt = max(1, len(self.offsets) if self.mode == "segments" else 1)
        now = time.time()
        self.slice_stats = [{"bytes": 0, "base": 0, "t": now, "speed": 0.0}
                            for _ in range(cnt)]

    def _note_slice(self, i, nb):
        """Record nb bytes written by connection i; keep a ~0.5 s rolling speed."""
        st = self.slice_stats[i]
        st["bytes"] += nb
        now = time.time()
        if now - st["t"] >= 0.5:
            span = now - st["t"]
            st["speed"] = (st["bytes"] - st["base"]) / span if span > 0 else 0.0
            st["t"] = now
            st["base"] = st["bytes"]

    def _pace(self, nb):
        """Sleep the time needed to honour BOTH this download's cap and the
        global (all-downloads) cap, in one cooperative (pausable) sleep."""
        w = max(self.pacer.compute_wait(nb), bandwidth.throttle(nb))
        if w > 0:
            Pacer.cooperative_sleep(w, self)

    def _adopt_state(self, st):
        self.token = st["token"]
        if st.get("save_dir"):
            self.save_dir = os.path.abspath(st["save_dir"])
        self.final_name = st["final_name"]
        self.total = st["total"]
        self.range_ok = st["range_ok"]
        self.mode = st["mode"]
        self.n = st.get("n", 1)
        self.state = st
        self.offsets = list(st.get("resume") or [0] * self.n)
        self._single_off = st.get("single_offset") or 0
        self._new_slice_stats()
        self._open_part(fresh=False)
        self._persist()

    def _open_part(self, fresh):
        p = state.part_path(self.token)
        fd = os.open(p, os.O_CREAT | os.O_RDWR)
        if fresh:
            if self.mode == "segments" and self.total:
                # reserve the full file so in-slice pwrite seeks land in place
                os.ftruncate(fd, self.total)
            else:
                # single stream grows naturally (a preallocated zero region
                # would corrupt a plain-GET append)
                os.ftruncate(fd, 0)
        elif self.total:
            os.ftruncate(fd, self.total)
        self._part = p
        self._fd = fd

    # ---------- workers ----------

    def _worker(self, i, s, e):
        off = self.offsets[i]
        backoff = 1.0
        while off <= e:
            if self._stop.is_set():
                self._persist(); return
            self._wait_pause()
            if self._stop.is_set():
                self._persist(); return
            stream = None
            try:
                stream = net.RangeStream(self.final_url, off, e)
                if stream.start > off:
                    off = stream.start  # server clamped; gap is unfillable
                end = stream.end
                while off <= end and not self._stop.is_set() \
                        and not self._paused.is_set():
                    data = stream.read(1 << 20)
                    if not data:
                        break
                    os.pwrite(self._fd, data, off)
                    off += len(data)
                    self.offsets[i] = off   # live progress, not just at slice end
                    self._bump()
                    self._note_slice(i, len(data))
                    self._pace(len(data))
                self.offsets[i] = off
                self._persist()
                if off > end:
                    self._slice_done()
                    return
                if self._stop.is_set():
                    return
                # Paused mid-slice: fall back to the outer loop, block on the
                # pause flag, then reopen this slice from `off`.
                continue
            except net.RangeNotSupported:
                # Rare: probe said ranges OK but a ranged GET got 200.
                self.error = "server stopped supporting Range mid-download"
                self._stop.set()
                return
            except (http.client.HTTPException, ConnectionError, TimeoutError,
                    OSError) as ex:
                self._retry_once()
                if self._retries > 12:
                    self.error = f"too many retries (last: {ex})"
                    self._stop.set()
                    return
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
            finally:
                if stream:
                    stream.close()

    def _single_worker(self):
        off = self._single_off
        backoff = 1.0
        while off < (self.total or float("inf")):
            if self._stop.is_set():
                self._persist(); return
            self._wait_pause()
            if self._stop.is_set():
                self._persist(); return
            stream = None
            try:
                if self.range_ok:
                    stream = net.RangeStream(self.final_url, off, None)
                    if stream.start > off:
                        off = stream.start
                    end = stream.end
                    while off <= end and not self._stop.is_set() \
                            and not self._paused.is_set():
                        data = stream.read(1 << 20)
                        if not data:
                            break
                        os.pwrite(self._fd, data, off)
                        off += len(data)
                        self._single_off = off   # live progress
                        self._bump()
                        self._note_slice(0, len(data))
                        self._pace(len(data))
                    self._single_off = off
                    self._persist()
                    if off > end:
                        self._all_done.set()
                        return
                    if self._stop.is_set():
                        return
                    continue  # paused: outer loop blocks, then resumes from off
                else:
                    # No range support: plain GET from byte 0 (no resume possible).
                    if off > 0:
                        os.ftruncate(self._fd, 0)  # cannot resume; restart clean
                        off = 0
                        self._single_off = 0
                    stream = net.RangeStream(self.final_url, 0, None)
                    if stream.total is not None and off == 0:
                        self.total = stream.total
                    end = stream.total if stream.total is not None else float("inf")
                    with open(self._part, "ab") as f:
                        while off < end and not self._stop.is_set() \
                                and not self._paused.is_set():
                            data = stream.read(1 << 20)
                            if not data:
                                break
                            f.write(data)
                            off += len(data)
                            self._single_off = off   # live progress
                            self._bump()
                            self._note_slice(0, len(data))
                            self._pace(len(data))
                    self._single_off = off
                    self._persist()
                    if off >= end:
                        self._all_done.set()
                        return
                    if self._stop.is_set():
                        return
                    if self._paused.is_set():
                        # A plain GET cannot resume mid-file; restart from 0.
                        os.ftruncate(self._fd, 0)
                        off = 0
                        self._single_off = 0
                    continue  # retry (server truncation, or post-pause restart)
            except net.RangeNotSupported:
                self.range_ok = False  # server ignored Range; use plain GET next pass
                if off > 0:
                    off = 0  # cannot resume without ranges; restart
                self._single_off = off
                backoff = 1.0
                continue
            except (http.client.HTTPException, ConnectionError, TimeoutError,
                    OSError) as ex:
                self._retry_once()
                if self._retries > 12:
                    self.error = f"too many retries (last: {ex})"
                    self._stop.set()
                    return
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
            finally:
                if stream:
                    stream.close()

    def _slice_done(self):
        with self._lock:
            self._done_slices += 1
            if self._done_slices == len(self.offsets):
                self._all_done.set()

    def _wait_pause(self):
        if self._paused.is_set():
            self._paused.wait()

    def _bump(self):
        self._dirty += 1 << 20
        now = time.time()
        with self._lock:
            if now - getattr(self, "_last_emit", 0) >= 0.25:
                self._last_emit = now
                self._emit("progress", bytes=self.progress_bytes(),
                           total=self.total, ts=now)

    def _retry_once(self):
        self._retries += 1

    # ---------- persistence / finish ----------

    def _persist(self):
        if self.state is None or self._part is None:
            return
        self.state["resume"] = list(self.offsets)
        self.state["single_offset"] = self._single_off
        state.save_state(state.state_path(self.token), self.state)

    def _save_loop(self):
        while True:
            # persist every 5 s; wake immediately when work is finished
            self._all_done.wait(5)
            if self._stop.is_set() or self._finished.is_set() or \
                    self._all_done.is_set():
                break
            self._persist()

    def _cleanup_canceled(self):
        if self.final_name is None:
            self._emit("failed", error="canceled before start")
            return False
        self._close_files()
        if self.state:
            state.prune(self.state)
        if self._part and os.path.exists(self._part):
            os.remove(self._part)
        self._emit("failed", error="canceled")
        return False

    def _finish(self):
        if self.total and self.progress_bytes() != self.total:
            self.error = f"incomplete: {self.progress_bytes()}/{self.total} bytes"
            self._emit("failed", error=self.error)
            return False
        self._close_files()
        # Checksum: verify before the file reaches the destination.
        self.sha256 = sha256_file(self._part)
        if self.sha256_expected and self.sha256 != self.sha256_expected:
            self.error = (f"SHA-256 mismatch: got {self.sha256[:16]}…, "
                          f"expected {self.sha256_expected[:16]}…")
            state.delete_state(state.state_path(self.token))
            try:
                os.remove(self._part)
            except OSError:
                pass
            self._emit("failed", error=self.error, sha256=self.sha256)
            return False
        final = os.path.join(self.save_dir, self.final_name)
        os.makedirs(self.save_dir, exist_ok=True)
        # The part lives in the global workdir; move the finished file into
        # the destination so only complete files ever appear there.
        shutil.move(self._part, final)
        state.delete_state(state.state_path(self.token))
        dur = time.time() - (self._started_at or time.time())
        self._emit("done", path=final, total=self.total, seconds=dur,
                    sha256=self.sha256)
        return True

    def _close_files(self):
        if self._fd is not None:
            try:
                os.fsync(self._fd)
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
