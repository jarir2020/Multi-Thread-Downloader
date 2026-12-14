"""Release history for the Changelog dialog.

Newest entries first. Kept as structured data (rather than Markdown in
the package) so the .deb carries it without any data files, and the
dialog renderer can show it in the current theme.
"""

import re

# (version, items) — newest first.
ENTRIES = [
    ("0.4.2", [
        "Cookie-aware downloads: MTD keeps a session cookie jar across the "
        "redirect/probe/ranged-GET flow, so downloads that require a cookie "
        "set by an earlier hop (e.g. behind a 302) are captured on every "
        "segment instead of failing (2026-12-14)",
        "Clear JS-gate error: when a site serves a “checking your browser” / "
        "JavaScript proof-of-work page instead of the file, MTD now fails "
        "with an actionable message (use the browser extension to send the "
        "link, or copy the final file URL) instead of a misleading "
        "“cannot reach URL”",
    ]),
    ("0.4.1", [
        "Remembered connections: the connection count that actually worked "
        "for a server is stored per host in the history database — "
        "re-adding the same URL (or another file on that host) starts with "
        "the remembered count instead of the 8-connection default; an "
        "explicitly chosen number always wins, and FTP stays single-"
        "connection by design (2026-12-14)",
    ]),
    ("0.4.0", [
        "Save-folder profiles: pick a profile in Add URLs — files are "
        "category-sorted under the profile's base folder "
        "(base/Documents, base/Music, …), so one click keeps a whole "
        "project organised; profiles are remembered in Settings",
        "Site grabber / “Grab site…”: list every file an HTTP index page "
        "or an FTP directory exposes, then queue them all at once "
        "(Select all / Add selected / Add all) — the down-them-all tool",
        "FTP downloads: FtpTask with resume support (RETR REST) for "
        "grabbed FTP listings",
        "Bangla (বাংলা) language support added to the i18n catalogs",
        "Browser-extension stream capture: record video/audio streams "
        "(HLS playlists, MSE blobs, direct media) while the browser keeps "
        "playing — the new content/page scripts hook SourceBuffer "
        "append-only, and HLS is fetched in the background service "
        "worker; MTD muxes HLS captures to .mp4 (ffmpeg) and records "
        "every finished capture in the history with its SHA-256",
    ]),
    ("0.3.6", [
        "New Changelog… dialog (top bar) showing the full release history "
        "from 0.1.0 to today",
    ]),
    ("0.3.5", [
        "Locale auto-detect: with language set to “Auto”, the UI follows "
        "LC_ALL / LC_MESSAGES / LANGUAGE / LANG; unsupported locales fall "
        "back to English",
        "Settings language picker now shows the detected locale next to Auto",
    ]),
    ("0.3.4", [
        "Download history is now a SQLite database (history.db) with a "
        "timestamp index; legacy history.jsonl is migrated once and consumed",
        "History search runs a real SQL query across every past run",
        "New leading icon column: per-file type glyph (📄 🎵 🎬 🖼 ⬇) on "
        "every row, matched to the category used for folder routing",
        "i18n framework: string catalogs with English as the source "
        "language; Spanish, French, German and Arabic ship with the app",
    ]),
    ("0.3.3", [
        "System-tray icon (D-Bus StatusNotifierItem, no new hard "
        "dependencies): live tooltip “N active · total speed”, left-click "
        "shows/hides the window, right-click gives Pause all / Resume all "
        "/ Quit",
        "“Keep running in tray when the window closes” option in Settings",
        "Themes: Light / Dark / High-contrast, persisted; dark and "
        "contrast themes also tint row names by file type",
    ]),
    ("0.3.2", [
        "SHA-256 verification: every finished download is digested before "
        "it moves into your folder; an expected digest (Add-URLs dialog or "
        "mt-cli --sha256) rejects mismatches so a bad file never reaches "
        "the destination",
        "History records now carry the file’s SHA-256",
        "Proxy settings: HTTPS CONNECT tunnel, absolute-form HTTP, "
        "probe and yt-dlp paths all go through it; persisted and "
        "available on the CLI (--proxy)",
    ]),
    ("0.3.1", [
        "Media downloads: paste a YouTube/other video URL and yt-dlp "
        "fetches it (needs yt-dlp + ffmpeg on PATH); pause/resume/cancel "
        "work, files land in the video category folder",
        "Browser extension can now take over the browser’s own "
        "downloads: while MTD is running, downloads start in MTD and "
        "keep the original filename",
    ]),
    ("0.3.0", [
        "Browser integration: localhost-only bridge (default port 55510) "
        "with a load-unpacked Chrome/Edge/Firefox extension — right-click "
        "any link, “Download with MTD”",
        "File categories: new downloads auto-sort into Documents / "
        "Music / Videos / Pictures (OS-standard folders), everything "
        "else to Downloads; every destination overridable in Settings",
        "Bulk delete: multi-select rows and remove them, with optional "
        "“also delete the finished files” / “also remove from history”",
    ]),
    ("0.2.8", [
        "Global bandwidth limit shared by every worker of every download "
        "(leaky bucket, smooth average rate) — set in Settings, persisted, "
        "CLI flag --global-kbps",
    ]),
    ("0.2.7", [
        "Multi-connection check: after probing Range support, MTD fires "
        "a few concurrent single-byte ranged GETs; servers that ignore "
        "parallel ranges fall back to a clean single-connection "
        "download automatically",
        "New Connections… window: one row per connection with its byte "
        "range, live done/total/%/speed, plus a “Combine & move” row "
        "that shows the merge step landing in your destination",
    ]),
    ("0.2.6", [
        "Download history (timestamp, URL, name, size, duration, "
        "destination) with a searchable History… window and per-record "
        "Retry / Open file / Open folder / Clear",
        "Per-download speed limit (KB/s) in the Add-URLs dialog and on "
        "the CLI (--limit-kbps)",
    ]),
    ("0.2.5", [
        "Right-click a row: Pause / Resume / Cancel & delete chunks / "
        "Open file / Open folder / View connections",
        "Cancel now provably wipes the partial + its state, so a "
        "re-added URL starts from byte 0",
        "Status-bar notice when the server ignores HTTP Range — a "
        "single stream that restarts from the beginning if interrupted",
    ]),
    ("0.2.4", [
        "HiDPI layout fix: row height and column minimums now derived "
        "from the real font metrics — no more sliced-off text on "
        "high-DPI displays",
        "Bottom action bar and status line can no longer be squeezed "
        "out of the window; top bar stacks when narrow; horizontal "
        "scrollbar appears automatically below the minimum width",
    ]),
    ("0.2.3", [
        "Compact value formatting (100 MB instead of 100.0 MB) with "
        "higher floor column widths so no value string clips",
    ]),
    ("0.2.2", [
        "Columns now recompute on every resize and exactly fill the "
        "window width — no more proportionally squished headers",
    ]),
    ("0.2.1", [
        "Live progress: %/speed/ETA update per 1 MB chunk, not only "
        "when a whole slice finishes",
        "Re-adding a URL resumes its interrupted download instead of "
        "spawning a duplicate row",
    ]),
    ("0.2.0", [
        "Partials and sidecars now live in a private workdir "
        "(~/.cache/mtd): your destination folder only ever receives "
        "the finished file",
        "Add-URLs dialog: Browse fixed, connections 1–32, save folder "
        "defaults to ~/Downloads",
        "Corrected table headers and a wider default window",
    ]),
    ("0.1.0", [
        "First public build: multi-connection segmented HTTP/HTTPS "
        "downloads (preallocated .part + per-slice sidecar), "
        "pause/resume/cancel, automatic restart-on-interruption, "
        "CLI (python3 -m mt.cli) and the Tkinter GUI with a live "
        "download table and queue, startup resume scan, and .deb "
        "packaging",
    ]),
]


def versions():
    """All known versions, newest first."""
    return [v for v, _ in ENTRIES]


def _ver_key(v):
    return tuple(int(p) for p in re.findall(r"\d+", v) or [0])


def is_sorted_newest_first():
    keys = [_ver_key(v) for v, _ in ENTRIES]
    return all(a >= b for a, b in zip(keys, keys[1:]))


def format_text():
    """Plain, theme-agnostic rendering for the dialog body."""
    out = []
    for v, items in ENTRIES:
        out.append(f"=== {v} ===")
        for it in items:
            out.append("• " + it)
        out.append("")
    return "\n".join(out).rstrip()
