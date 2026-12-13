# Multi-Thread-Downloader

Lightweight, cross-platform download manager — an IDM-style alternative.
Multi-connection segmented HTTP/HTTPS downloads with live progress, speed,
ETA, pause/resume, and restart-safe state. No dependencies: Python 3.10+
stdlib only.

**v0.1 — engine + CLI + GUI.** Startup-resume scan (M3) is next; see
[PLAN-v0.1.md](PLAN-v0.1.md). The full feature spec lives in
[Plan.md](Plan.md).

## Quick start

```bash
# GUI
python3 -m mt

# 8 connections, save to ~/Downloads
python3 -m mt.cli "https://example.com/file.zip"

# 16 connections, custom dir
python3 -m mt.cli URL1 URL2 -o ~/Videos -n 16

# force single connection / never resume an existing download
python3 -m mt.cli URL --single
python3 -m mt.cli URL --force-new
```

**Pause / resume:** `Ctrl-C` once pauses gracefully (state is persisted to a
sidecar file next to the `.part` file). Re-run the same command to resume
from where it left off. `Ctrl-C` again aborts and cleans up.

## How it works

- A probe request detects file size and `Range` support.
- The file is preallocated (`<name>.part`) and split into N byte slices;
  each worker thread `seek`s into its slice — no separate merge step, the
  finished `.part` is just renamed.
- Servers without `Range` support automatically fall back to a single stream.
- Per-slice offsets are persisted to `<name>.mtdl.json`, so an interrupted
  download (Ctrl-C, crash, reboot) resumes exactly where it stopped.

## Tests

```bash
python3 -m unittest discover -s tests
```
