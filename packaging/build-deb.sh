#!/usr/bin/env bash
# Build mtd_<version>_<arch>.deb — no root needed (dpkg-deb --root-owner-group).
# Usage: ./packaging/build-deb.sh [arch]     (default: host dpkg arch, else amd64)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

VER="$(python3 -c 'from mt import __version__; print(__version__)')"
ARCH="${1:-$(dpkg --print-architecture 2>/dev/null || echo amd64)}"
OUT="dist/mtd_${VER}_${ARCH}.deb"
STAGE="dist/stage-mtd"

rm -rf dist
mkdir -p "$STAGE/DEBIAN" \
         "$STAGE/usr/bin" \
         "$STAGE/usr/lib/python3/dist-packages" \
         "$STAGE/usr/share/applications" \
         "$STAGE/usr/share/icons/hicolor/scalable/apps"

# --- package code (no caches) ---
cp -r mt "$STAGE/usr/lib/python3/dist-packages/"
find "$STAGE" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true

# --- launchers ---
cat > "$STAGE/usr/bin/mt" <<'PY'
#!/usr/bin/env python3
"""Multi-Thread Downloader — GUI launcher."""
from mt.ui.app import main

if __name__ == "__main__":
    main()
PY

cat > "$STAGE/usr/bin/mt-cli" <<'PY'
#!/usr/bin/env python3
"""Multi-Thread Downloader — CLI launcher."""
import sys
from mt.cli import main

if __name__ == "__main__":
    main(sys.argv[1:])
PY
chmod 755 "$STAGE/usr/bin/mt" "$STAGE/usr/bin/mt-cli"

# --- desktop entry + icon ---
cp packaging/mt.desktop "$STAGE/usr/share/applications/"
cp packaging/mt.svg "$STAGE/usr/share/icons/hicolor/scalable/apps/"

# --- control ---
cat > "$STAGE/DEBIAN/control" <<CTRL
Package: mtd
Version: ${VER}
Section: utils
Priority: optional
Architecture: ${ARCH}
Depends: python3 (>= 3.10), python3-tk
Recommends: python3-dbus, python3-gi
Maintainer: Jarir Ahmed <jarir1114@gmail.com>
Description: Multi-Thread Downloader - IDM-style download manager
 Multi-connection segmented HTTP/HTTPS downloads with a GUI and CLI:
 live progress, speed and ETA, pause/resume, queue, and restart-safe
 state. Python standard library only; the system-tray icon is optional
 and needs the Recommended packages (D-Bus) plus a tray host.
CTRL
chmod 644 "$STAGE/DEBIAN/control"

if command -v dpkg-deb >/dev/null 2>&1; then
    dpkg-deb --build --root-owner-group -Zxz "$STAGE" "$OUT"
else
    rm -rf "$STAGE"
    echo "error: dpkg-deb not found — install it with: sudo apt install dpkg-dev" >&2
    exit 1
fi

rm -rf "$STAGE"
echo "built: $OUT"
