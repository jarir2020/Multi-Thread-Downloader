# Plan v0.1 — Minimal Download Manager (MVP)

**Goal:** a working desktop app: paste URL → multi-connection download with live progress / speed / ETA → pause, resume, cancel. Downloads survive an app restart.

**Stack (defaults chosen):**
- Python 3.14, **stdlib only** (`urllib`, `http.client`, `threading`, `sqlite3`-not-used, `tkinter`) — zero install, runs immediately. (Tkinter verified available.)
- State: one JSON sidecar per download; partials + sidecars live in a global workdir (`~/.cache/mtd`, override `MTD_WORKDIR`) keyed by a per-download token — destination folders only ever receive finished files (moved in on completion).

## In scope (v0.1)

**Engine**
1. HTTP/HTTPS download. Probe with a ranged GET to detect `Accept-Ranges` + `Content-Length`.
2. Split into N segments (default 8, configurable 1–32). Preallocate `<name>.part` (ftruncate); each worker thread seeks into its slice and streams — no separate merge step, finish = rename to final name.
3. Server without Range support → single-stream download, offset-resume still works.
4. Pause / resume: per-segment done-offsets persisted to the sidecar on pause, every N seconds, and on exit.
5. Cancel: stop workers, delete `.part` + sidecar.
6. Auto-retry (×3, backoff) on connection errors/5xx; timeouts on idle connections.
7. Queue: max 3 concurrent downloads, rest queued FIFO.
8. Filename conflict: `name (1).zip`, `name (2).zip`…

**GUI (Tkinter)**
- Table: name · URL · size · downloaded · % · speed · ETA · status
- Add URL dialog (one or many URLs per paste), default save dir `~/Downloads`
- Per-row Pause / Resume / Cancel; bulk pause-all
- Engine → UI via thread-safe queue, UI polls every 250 ms; speed = 2 s rolling window

**Reliability**
- On startup: scan save dir for `.part` + sidecar → list as "interrupted, resume?"
- Detect disk full / permissions → mark failed with a message, don't crash
- No zombie threads: workers always exit on pause/cancel/completion

## Out of scope (later, per Plan.md sections)
Browser integration · media/yt-dlp · categories · proxy · themes/tray/i18n · checksums · history DB · CLI · torrent/metalink

## Layout
```
mt/
  main.py        # entry point → GUI
  cli.py         # M1 smoke test: python -m mt.cli <url>
  engine/task.py    # DownloadTask state machine (queued→downloading→paused→done/failed)
  engine/net.py     # ranged GET helper, retry/backoff, range-capability probe
  engine/segments.py# split + worker pool writing into preallocated .part
  engine/state.py   # sidecar save/load/verify
  engine/queue.py   # scheduler (max concurrent = 3)
  ui/app.py         # Tkinter window, table, add-URL dialog, poll loop
tests/
  test_segments.py  # split math, overlap-free, full coverage
  test_state.py     # sidecar round-trip, resume offsets
```

## Milestones
- **M1 — engine + CLI:** ✅ `python -m mt.cli <url>` downloads with 8 connections and prints speed; Ctrl-C mid-download, re-run → resumes from saved offsets. Verified with File-List.txt URLs (5/10/100 MB, byte-exact vs single-connection).
- **M2 — GUI:** ✅ `python -m mt` — Tkinter table (progress/speed/ETA/status), add-URL dialog, pause/resume/cancel, queue (max 3 concurrent). Verified headlessly through a real download.
- **M3 — durability:** ✅ startup resume scan (`Task.adopt` + `state.scan_resumable`) lists interrupted downloads on launch; Resume/Cancel + Resume All act on them; queue + concurrency cap retained; no-range resume restarts clean.
- **Packaging:** ✅ `./packaging/build-deb.sh` → `dist/mtd_<ver>_<arch>.deb` (GUI + CLI launchers, desktop entry, icon). Installed and verified on this box.

## Shipped since v0.1 (0.2.x → 0.4.2)
- **0.2.x:** workdir partials + move-on-finish (no folder bloat), live
  per-chunk progress, URL de-duplication, HiDPI-safe columns, per-connection
  speed limit (`--limit-kbps`), download history, multi-connection check
  (parallel-range probe → single-connection fallback), live
  Connections/merge view.
- **0.3.0:** global bandwidth limit (shared leaky bucket, `--global-kbps`,
  Settings), file categories (OS-standard folders, overridable, auto-sort
  toggle), browser bridge (localhost HTTP + MV3 extension,
  `extensions/mtd/`), bulk delete (records ± finished files ± history).
- **0.3.1:** media/yt-dlp support (workdir partials, title-named moves,
  pause/resume/cancel, ffmpeg merge), browser download take-over with
  health-gated cancel, browser filename preserved (`name_hint`).
- **0.3.2:** SHA-256 verification (expected-digest gate before the file
  reaches the destination + digest in history), proxy support
  (HTTPS CONNECT tunnel / absolute-form HTTP, yt-dlp `--proxy`, Settings).
- **0.3.3:** system-tray icon (D-Bus StatusNotifierItem, show/hide +
  pause/resume/quit menu, live tooltip, optional minimize-to-tray),
  light/dark/high-contrast themes with per-category row tints.
- **0.3.4:** SQLite history DB (auto-migrates the legacy JSONL; indexed
  cross-run search), per-file icon column (category glyphs in the table),
  i18n framework (Settings language picker; English is the source
  language, so default behaviour is unchanged).
- **0.3.5:** locale auto-detect for i18n — "Auto" is the default language
  and follows LC_ALL/LC_MESSAGES/LANGUAGE/LANG on each start; explicit
  picker choices still pin the language.
- **0.3.6:** Changelog… dialog (top bar, themed scrollable view of the
  release history from 0.1.0; button label translated in all catalogs).
- **0.4.0:** save-folder profiles (Add-URLs profile picker → files
  category-sorted under `<profile>/<Label>`, remembered in Settings),
  Bangla (বাংলা) i18n catalog, site grabber / down-them-all (list an HTTP
  index page or FTP directory, queue them all via FtpTask with resume),
  browser-extension stream capture (MSE SourceBuffer hook + HLS
  background fetch → bridge `/stream/*` → `streamer.StreamTask`, muxed
  with ffmpeg when available, recorded in history with SHA-256; playback
  is never interrupted).
- **0.4.1:** remembered connections — the connection count that
  completed a download is stored per host in `history.db` (`url_conns`
  table, keyed `scheme://host[:port]`); re-adding the URL (or another
  file on that host) starts with the remembered count instead of the
  8-connection default. An explicitly chosen number always wins and is
  re-remembered (last write wins); FTP stays single-connection by design;
  both the GUI and the CLI (`mt-cli`) recall/remember.
- **0.4.2:** cookie-aware downloads (process-wide session cookie jar kept
  across the redirect/probe/ranged-GET flow, so a cookie set by an earlier
  hop is replayed on every segment) + a clear JS-gate error (a
  “checking your browser” / proof-of-work page now fails with an actionable
  message pointing at the browser extension / copy-the-final-URL path,
  instead of a misleading “cannot reach URL”).

## Acceptance
- 100 MB test file completes byte-exact (compare md5 to server copy) at multi-connection speed
- Kill app mid-download → restart → resume → still byte-exact
- Non-range server (or forced flag) → single-stream fallback works
- Pause/resume/cancel never leave zombie threads or corrupt files
