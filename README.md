# Multi-Thread-Downloader

Lightweight, cross-platform download manager — an IDM-style alternative.
Multi-connection segmented HTTP/HTTPS downloads with live progress, speed,
ETA, pause/resume, and restart-safe state. No dependencies: Python 3.10+
stdlib only.

**v0.4 — engine + CLI + GUI.** Save-folder profiles, a site grabber
(down-them-all for HTTP index pages and FTP listings), stream capture in
the browser extension, Bangla, browser bridge, categories, bulk delete,
history, and per/global speed limits. See [PLAN-v0.1.md](PLAN-v0.1.md);
the full feature spec lives in [Plan.md](Plan.md).

## Quick start

```bash
# GUI
python3 -m mt

# 8 connections, save to ~/Downloads
python3 -m mt.cli "https://example.com/file.zip"

# 16 connections, custom dir, 2 MB/s cap on this download
python3 -m mt.cli URL1 URL2 -o ~/Videos -n 16 --limit-kbps 2048
```

**Pause / resume:** `Ctrl-C` once pauses gracefully (state is persisted to a
sidecar in the workdir). Re-run the same command to resume from where it left
off. `Ctrl-C` again aborts and cleans up.

## How it works

- A probe request detects file size and `Range` support.
- **Multi-connection check:** MTD fires a few parallel single-byte ranged
  requests to confirm the server tolerates concurrent connections. It does
  (and supports byte ranges) → multi-connection segmented download; it
  doesn't → single connection.
- The partial file is preallocated **in a global workdir** (`~/.cache/mtd`,
  override with `MTD_WORKDIR`) and split into N byte slices; each worker
  thread `seek`s into its slice — no separate merge step.
- When the download finishes, the complete file is **moved** into your
  destination, so download folders only ever hold finished files.
- Servers without `Range` support automatically fall back to a single
  stream.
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

## Per-download controls

- **Right-click a row** (or select it and use the bottom buttons):
  - **Pause** — stops the workers but keeps the chunks, so Resume continues
    from where it stopped.
  - **Resume** — continues the paused download in place.
  - **Cancel & delete chunks** — stops *and* deletes the partial chunks;
    the next time you add the URL it starts from the beginning.
  - **Delete record(s)…** — bulk-delete selected rows; optionally also
    remove their finished files and their history entries.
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

## Per-download speed limit

Add a **Speed limit (KB/s)** in the Add-URLs dialog (blank = unlimited). The
cap is enforced per download across all of its connections with a smooth
leaky-bucket pacer, so `mt-cli URL --limit-kbps 2048` or the GUI both hold
the transfer to roughly that rate.

## Global bandwidth limit

**Settings… → Global bandwidth limit** caps the *combined* throughput of all
simultaneous downloads (blank = unlimited). It is enforced by a single
shared leaky bucket that every worker consults alongside its per-download
cap. The choice is persisted in `~/.local/share/mtd/settings.json` and shown
in the top bar ("Global cap: …"). CLI: `mt-cli URL --global-kbps 512`.

## System tray

On desktop Linux (session D-Bus + `python3-dbus`/PyGObject, both present on
GNOME/KDE/XFCE systems) MTD registers a **StatusNotifierItem** tray icon —
no extra packages. Left-click shows/hides the window; right-click menu:
Pause all, Resume all, Quit. The tooltip shows the live "N active · speed".
**Settings… → Appearance → "Keep running in tray when the window
closes"** turns the window close button into a minimize-to-tray. Without a
tray host (e.g. some Wayland compositors) the icon simply isn't shown and
the app runs window-only — nothing else changes.

## Themes

**Settings… → Appearance** or right-click → **Theme** picks **Light**,
**Dark** or **High-contrast** (persisted). Dark and contrast also tint each
row's name by file type — video blue, music purple, pictures green,
documents amber — so a busy table is scannable at a glance.

## Checksum verification

Every finished download has its **SHA-256** computed in the workdir *before*
the file is moved to the destination, and the digest is shown in the
status bar and stored in the history (History… → SHA-256 column). If you
supply an expected digest — the **Expected SHA-256** field in the Add-URLs
dialog (single URL) or `mt-cli … --sha256 <hex>` — a mismatch means the
file is **not** moved into the destination: the partial is deleted and the
row is marked failed with `SHA-256 mismatch`. A match prints `✓ verified`.

## Proxy

**Settings… → Proxy** (e.g. `http://127.0.0.1:10808`, persisted) routes all
requests through it: probes and transfers open a `CONNECT` tunnel for HTTPS
and send absolute-form requests for plain HTTP; yt-dlp media downloads get
`--proxy`. The CLI also accepts `mt-cli … --proxy http://127.0.0.1:10808`.
Leave the field blank for direct connections.

## File categories

With **Auto category** on (default; toggle it in the Add-URLs dialog or in
Settings…), each new download is sorted by file type into the OS-standard
folder — Documents / Music / Video / Pictures — with everything else going
to the Downloads folder. Per-category destination folders can be overridden
in **Settings… → Category folders**.

## Media (YouTube & co. via yt-dlp)

MTD stays dependency-free, but if **yt-dlp** is on your `PATH`
(`~/.local/bin/yt-dlp` works; override the binary with `MTD_YTDLP`), links
to known media hosts (YouTube, youtu.be, Vimeo, TikTok, Twitch,
SoundCloud, X, Instagram, …) are delegated to it instead of the HTTP
engine:

- the video is probed for its title (shown in the table row), streamed into
  the **workdir** — your destination folder never holds partials — and
  ffmpeg-merged; on completion the file is moved into the destination
  (category rules still apply).
- **Pause** terminates yt-dlp (its `.part` is kept), **Resume** re-runs it
  and it picks up where it stopped; **Cancel** deletes the partial.
- The Connections window shows it as *media (yt-dlp)* with the ffmpeg
  merge step.
- The per-download KB/s cap maps to yt-dlp `--limit-rate`.
- Without yt-dlp the GUI still lists the URL as a normal download; a media
  URL then just fetches the HTML page (install yt-dlp for real media).

## Browser integration

The GUI runs a **localhost-only HTTP bridge** (default port 55510, shown in
the top bar; change it in Settings…). A small browser extension
(`extensions/mtd/` — Chrome / Edge / Firefox, Manifest V3) adds a
right-click **“Download with MTD”** on links: it POSTs the URL to the
bridge, which adds it to the download queue. The server binds to
`127.0.0.1` only, so no network interface is exposed.

Setup:
1. In the browser, open `chrome://extensions` (or `about:addons`), enable
   *Developer mode*, “Load unpacked” → select the `extensions/mtd` folder.
2. Click the extension icon; confirm the port matches “Bridge: port …” in
   the MTD top bar (default 55510). The Test button checks connectivity.
3. Right-click any link → **Download with MTD**.

**Take over the browser's downloads:** tick **“Take over browser
downloads”** in the extension's popup. From then on, when the browser
would start its own download, the extension first checks the MTD bridge
health (5 s cache) and, if MTD is running, cancels the browser's download
and hands the URL (with its original filename) to MTD. If MTD is *not*
running, the browser keeps the download — nothing is lost.

## Download history

Finished downloads are recorded in a **SQLite database**
(`~/.local/share/mtd/history.db`, override with `MTD_DATA_DIR`), so history
persists and stays searchable across any number of runs — the legacy
`history.jsonl` is imported automatically on first use. The **History…**
button opens the searchable list (name, date, size, duration, average
speed, SHA-256, save path) with a text query over name/URL/path, plus
**Retry** (re-adds the URL, respecting de-duplication), **Open file /
Open folder**, and **Clear**.

## Remembered connections

The connection count that actually completed a download for a given
**server** is stored in the same database (`url_conns` table in
`history.db`, keyed by `scheme://host[:port]`). Re-adding that URL — or
any other file on the same host — starts with the remembered count
instead of the 8-connection default (the status bar notes it:
`added 1 · 1 with remembered connections`). The rules:

- an **explicitly chosen** number in the dialog/CLI always wins, and is
  re-remembered (last write wins, so a better count finds its way in)
- the remembered value is written both when a download is queued and when
  it **finishes** (with the count that actually ran), so it self-corrects
- **FTP is excluded** — it is single-connection by protocol

## Cookie-aware downloads & JS gates

- **Cookie-aware**: MTD keeps a process-wide session **cookie jar**. As it
  walks redirects it records any `Set-Cookie` headers, and replays them on
  every ranged GET. Downloads that require a cookie set by an earlier hop
  (e.g. behind a 302) are therefore captured on every segment instead of
  failing.
- **JS gates**: when a site answers with a “Checking your browser” /
  JavaScript proof-of-work page instead of the file (common on mirror
  sites), MTD fails with a clear, actionable message — use the **MTD
  browser extension** to send the link to the manager (the extension hands
  MTD the final file URL that a real browser would reach), or copy that
  final URL yourself. MTD downloads raw bytes and does not run that JS.

## Per-file icons

Each table row carries a leading **icon column** with a glyph for its file
type — 🎬 video, 🎵 music, 📄 documents, 🖼️ pictures, ⬇ everything
else (the same categories as the folder routing). In dark/contrast themes
the name text is tinted to match, so a busy table stays scannable.

## Languages (i18n)

**Settings… → Appearance → Language** picks the UI language. The default is
**Auto**, which follows your OS locale (`LC_ALL` / `LC_MESSAGES` /
`LANGUAGE` / `LANG`) on every start, so the app matches the language of
your system without any setup; choose a specific language to pin it.
English, Español, Français, Deutsch, العربية and বাংলা ship — the choice
persists, and any untranslated string falls back to English so partial
catalogs never leave blanks. Add your own catalog in `mt/i18n.py`
(source strings are the English labels).

## Save-folder profiles

Instead of one global “Auto category” folder set, the Add-URLs dialog has a
**Save profile** picker. A profile is a base folder you name once (kept in
Settings); while it is selected, every download is category-sorted *under
it* — `profile/Documents`, `profile/Music`, `profile/Video`,
`profile/Pictures`, with “Other” files landing in the profile folder
itself. This is how you keep a whole batch (a site grab, a playlist, a
project) in its own tree. “(default folders)” uses the usual
OS-standard locations.

## Site grabber (down-them-all)

The top-bar **Grab site…** window lists every file an index page exposes —
an HTTP directory listing (`fileindex`-style pages) or an **FTP**
directory (e.g. `ftp://host/pub/videos/`) — with **List…** walking one
subdirectory level deeper per repeat. Then **Select all / Add selected /
Add all** queue the listing in one shot (FTP entries download through the
dedicated `FtpTask`, which supports resume). This is the “the page has 100
videos and I want them all” tool.

## Stream capture (browser extension)

The extension can record what a tab is *playing*, without pausing it:

- **MSE / DASH** players (the common case) — `page.js` (a MAIN-world
  content script) wraps `SourceBuffer.appendBuffer` and hands every chunk
  to MTD *after* the player already consumed it, so playback never stutters.
- **HLS** streams — the background service worker fetches the playlist and
  each segment in the background and posts them to the bridge; MTD assembles
  and muxes them to a single file on finish.
- **Direct** media URLs are simply routed to the normal download engine.

Use the extension popup’s **Grab media stream** box: type the capture name,
*Start capture*, let it play, then *Stop & save*. The capture appears in
the MTD table as a `streaming` row and, when finished, is recorded in the
history like any other download.

## Changelog

The top-bar **Changelog…** button opens a scrollable, themed view of the
full release history (from 0.1.0 to the current version, newest first).
The data lives in `mt/changelog.py` as structured entries, so the
`.deb` carries it without any extra data files — add a new entry there
for each release.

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
