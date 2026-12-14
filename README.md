# Multi-Thread-Downloader

Lightweight, cross-platform download manager — an IDM-style alternative.
Multi-connection segmented HTTP/HTTPS downloads with live progress, speed,
ETA, pause/resume, and restart-safe state. No dependencies: Python 3.10+
stdlib only.

**v0.2 — engine + CLI + GUI.** Duplicate-URL guard, live per-chunk progress,
partials in `~/.cache/mtd`, restart-safe resume scan. See
[PLAN-v0.1.md](PLAN-v0.1.md); the full feature spec lives in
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
- The partial file is preallocated **in a global workdir**
  (`~/.cache/mtd`, override with `MTD_WORKDIR`), split into N byte slices;
  each worker thread `seek`s into its slice — no separate merge step.
- When the download finishes, the complete file is **moved** into your chosen
  destination, so download folders only ever hold finished files and are
  never bloated with `.part` chunks.
- Servers without `Range` support automatically fall back to a single stream.
- **Multi-connection check:** before splitting a download, MTD fires a few
  parallel single-byte ranged requests to confirm the server actually
  tolerates concurrent connections. It does (and supports byte ranges) →
  multi-connection segmented download; it doesn't → single connection. This
  is why some servers download fine but can't be split across connections.
- Per-slice offsets are persisted to a sidecar in the workdir, so an
  interrupted download (Ctrl-C, crash, reboot) resumes exactly where it
  stopped.

## Resume after restart

On launch the GUI scans the workdir (`~/.cache/mtd`) for interrupted
downloads (a sidecar + partial with no finished file) and lists them as
*interrupted*. **Resume / Resume All** picks them back up from the saved
offsets; **Cancel** discards them. This is also what makes a
crash-or-reboot recoverable. Re-adding the same URL is de-duplicated: it
resumes the existing download instead of starting a second one.

## Per-download speed limit

Add a **Speed limit (KB/s)** in the Add-URLs dialog (blank = unlimited). The
cap is enforced per download across all of its connections with a smooth
leaky-bucket pacer, so `mt-cli URL --limit-kbps 2048` or the GUI both hold
the transfer to roughly that rate.

## Global bandwidth limit

**Settings… → Global bandwidth limit** caps the *combined* throughput of all
simultaneous downloads (blank = unlimited). It is enforced by a single
shared leaky bucket that every worker consults alongside its per-download
cap, so two 500 KB/s downloads can't together blow past a 600 KB/s global
cap. The choice is persisted in `~/.local/share/mtd/settings.json` and shown
in the top bar ("Global cap: …"). CLI: `mt-cli URL --global-kbps 512`.

## Download history

Finished downloads are appended to `~/.local/share/mtd/history.jsonl`
(override with `MTD_DATA_DIR`). The **History…** button opens a searchable
list (name, date, size, duration, average speed, save path) with **Retry**
(re-adds the URL, respecting de-duplication), **Open file / Open folder**,
and **Clear**.

## Per-download controls

- **Right-click a row** (or select it and use the bottom buttons):
  - **Pause** — stops the workers but keeps the chunks, so Resume continues
    from where it stopped.
  - **Resume** — continues the paused download in place.
  - **Cancel & delete chunks** — stops *and* deletes the partial chunks;
    the next time you add the URL it starts from the beginning.
- The status bar notes when a server **does not support HTTP Range**
  (byte-range) requests: such downloads run as a single stream and can't be
  resumed — if interrupted they restart from 0. Servers with Range support
  are split across the chosen number of connections.

## Per-connection progress view

**Connections…** (bottom bar) or right-click → *View connections…* opens a
live window for the selected download: one row per connection showing its
byte range, progress, %, speed and state — plus the final **combine & move**
step that assembles the part file and moves it into your destination folder
once every connection has finished. Single-connection downloads show one
row; the header also reports whether the server accepts parallel ranges.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Packaging (Debian/Ubuntu)

```bash
./packaging/build-deb.sh            # -> dist/mtd_<ver>_amd64.deb
sudo dpkg -i dist/mtd_<ver>_amd64.deb
mt        # launch the GUI
mt-cli    # use from the terminal
```

The `.deb` installs the `mt` package to `dist-packages`, plus `/usr/bin/mt`,
`/usr/bin/mt-cli`, a desktop entry and an icon. Requires `python3` (≥ 3.10)
and `python3-tk`. Rebuild with `./packaging/build-deb.sh <arch>` to target a
different architecture (e.g. `arm64`).
