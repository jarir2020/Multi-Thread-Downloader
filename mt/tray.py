"""System-tray icon via D-Bus StatusNotifierItem (SNI).

Uses python3-dbus + PyGObject only (both common on desktop Linux); no new
hard dependency. One GLib main-loop thread owns all D-Bus I/O and never
touches Tk: commands (tooltip/title updates, stop) arrive through a
thread-safe queue drained every 200 ms; incoming events (clicks, menu
actions) are handed to the GUI through ``event_queue`` which the Tk poll
loop drains. Without a session bus the service no-ops and the app simply
has no tray icon.
"""

import os
import queue
import threading
import time

ITEM_IFACE = "org.kde.StatusNotifierItem"
MENU_IFACE = "org.freedesktop.DBusMenu"
WATCHER_IFACE = "org.kde.StatusNotifierWatcher"
PROPS_IFACE = "org.freedesktop.DBus.Properties"

try:
    import dbus
    import dbus.service      # noqa: F401
    _HAS_DBUS = True
except ImportError:
    _HAS_DBUS = False

MENU_ITEMS = [
    (1, "Show / hide window", "show"),
    (2, "Pause all", "pause_all"),
    (3, "Resume all", "resume_all"),
    (4, "", None),            # separator
    (5, "Quit Multi-Thread Downloader", "quit"),
]


# ---------- icon (raw RGBA pixmaps, SNI IconPixmap format) ----------

def _rgba_icon(size):
    """Rounded blue square with a white down-arrow, as (w, h, length, bytes)."""
    w = h = size
    buf = bytearray(w * h * 4)
    pad = max(1, w // 8)
    for y in range(h):
        for x in range(w):
            i = (y * w + x) * 4
            dx = min(x, w - 1 - x)
            dy = min(y, h - 1 - y)
            if dx < pad and dy < pad and dx + dy < pad:
                continue                       # rounded corner
            cx = w / 2
            ax = w * 0.30
            shaft_top = h * 0.20
            tri_top = h * 0.58
            in_shaft = ax <= x <= w - ax and shaft_top <= y < tri_top
            in_tri = (tri_top <= y < h * 0.78 and
                      abs(x - cx) <= (y - tri_top + 1) * (w * 0.24 / (h * 0.20)))
            buf[i:i + 4] = b"\xff\xff\xff\xff" if (in_shaft or in_tri) else \
                b"\x35\x64\xc9\xff"          # #3564C9
    return (w, h, len(buf), bytes(buf))


def icon_pixmaps():
    """SNI IconPixmap value: a(iiiay) — [(w, h, length, rgba_bytes), ...]."""
    return [_rgba_icon(22), _rgba_icon(32), _rgba_icon(48)]


# ---------- tray service ----------

class TrayService:
    """Owns the SNI D-Bus service. GUI-side actions arrive as strings via
    ``event_queue`` ("show", "pause_all", "resume_all", "quit")."""

    def __init__(self, title="Multi-Thread Downloader"):
        self.title = title
        self.event_queue = queue.Queue()
        self._cmd_q = queue.Queue()
        self._thread = None
        self._bus = None
        self._loop = None
        self._item = None
        self._running = False
        self._tooltip = "0 downloads"
        self._title_prop = title

    # -- capability / lifecycle --

    @staticmethod
    def available():
        try:
            import dbus          # noqa: F401
        except ImportError:
            return False
        if os.name != "posix":
            return False
        addr = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
        return "path=" in addr and os.path.exists(addr.split("path=", 1)[-1])

    def start(self):
        """Start the D-Bus thread. Returns True when the service is up."""
        if not self.available() or self._running:
            return False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        deadline = time.time() + 6
        while time.time() < deadline:
            if self._running:
                return True
            if not self._thread.is_alive():
                return False
            time.sleep(0.1)
        return False

    def stop(self):
        if self._running:
            self._cmd_q.put(("stop", None))

    # -- commands from the GUI thread --

    def set_tooltip(self, text):
        self._cmd_q.put(("tooltip", text))

    def _run(self):
        import dbus
        import dbus.service
        import dbus.mainloop.glib
        import gi
        gi.require_version("GLib", "2.0")
        from gi.repository import GLib

        # D-Bus connection attached to a GLib main loop on this thread
        gloop = dbus.mainloop.glib.DBusGMainLoop()
        bus = dbus.bus.BusConnection(mainloop=gloop)
        svc = dbus.service.BusName("org.kde.StatusNotifierItem-%d-1" % os.getpid(),
                                   bus)
        self._item = _StatusNotifierItem(self, svc, "/StatusNotifierItem")
        _DbusMenu(self, svc, "/Menu")
        self._bus = bus
        self._running = True

        # best-effort registration with the tray host
        try:
            watcher = bus.get_object(WATCHER_IFACE, "/StatusNotifierWatcher")
            watcher.RegisterStatusNotifierItem(
                dbus.ObjectPath("/StatusNotifierItem"), dbus.UInt32(0))
        except Exception:
            pass                     # no tray host: icon simply not shown

        self._loop = GLib.MainLoop()
        GLib.timeout_add(200, self._drain_commands)
        self._loop.run()
        try:
            svc.remove()
        except Exception:
            pass
        self._running = False

    def _drain_commands(self):
        while True:
            try:
                cmd, val = self._cmd_q.get_nowait()
            except queue.Empty:
                return True
            if cmd == "stop":
                if self._loop is not None:
                    self._loop.quit()
                return False
            elif cmd == "tooltip":
                self._tooltip = val
                self._notify_tooltip()
            else:
                pass
        return True

    def _notify_tooltip(self):
        """Push the updated ToolTip property to the tray host."""
        import dbus
        if self._item is None:
            return
        tip = dbus.Struct(
            [dbus.String(""), dbus.String(""), dbus.String(self.title),
             dbus.Array([self._tooltip], signature="s")],
            signature="sssas")
        self._item.PropertiesChanged(
            "org.kde.StatusNotifierItem",
            dbus.Dictionary({"ToolTip": tip}, signature="sv"),
            dbus.Array([], signature="s"))


if _HAS_DBUS:

    class _StatusNotifierItem(dbus.service.Object):
        def __init__(self, tray, bus_name, path):
            import dbus
            super().__init__(bus_name, path)
            self.tray = tray

        @dbus.service.signal(PROPS_IFACE, signature="sa{sv}as")
        def PropertiesChanged(self, interface, changed, invalidated):
            pass

        @dbus.service.method(PROPS_IFACE, in_signature="ss", out_signature="v")
        def Get(self, interface, prop):
            import dbus
            t = self.tray
            pix = dbus.Array([
                dbus.Struct([dbus.Int32(w), dbus.Int32(h), dbus.Int32(len(d)),
                             dbus.Array(list(d), signature="y")],
                            signature="iiiay")
                for (w, h, _, d) in icon_pixmaps()
            ], signature="(iiiay)")
            props = {
                "Category": dbus.String("Application"),
                "Id": dbus.String("mtd"),
                "Title": dbus.String(t.title),
                "Status": dbus.String("Normal"),
                "IconName": dbus.String(""),
                "IconThemePath": dbus.String(""),
                "IconPixmap": pix,
                "ToolTip": dbus.Struct(
                    [dbus.String(""), dbus.String(""), dbus.String(t.title),
                     dbus.Array([t._tooltip], signature="s")],
                    signature="sssas"),
                "Menu": dbus.ObjectPath("/Menu"),
                "WindowId": dbus.UInt32(0),
            }
            return props.get(prop)

        @dbus.service.method(PROPS_IFACE, in_signature="s", out_signature="a{sv}")
        def GetAll(self, interface):
            import dbus
            out = {}
            for p in ("Category", "Id", "Title", "Status", "IconName",
                      "IconThemePath", "Menu", "WindowId"):
                out[p] = self.Get(interface, p)
            return dbus.Dictionary(out, signature="sv")

        @dbus.service.method(ITEM_IFACE, in_signature="ii")
        def Activate(self, x, y):
            self.tray.event_queue.put("show")

        @dbus.service.method(ITEM_IFACE, in_signature="ii")
        def SecondaryActivate(self, x, y):
            self.tray.event_queue.put("show")

        @dbus.service.method(ITEM_IFACE, in_signature="ss")
        def Scroll(self, delta, direction):
            pass


    class _DbusMenu(dbus.service.Object):
        def __init__(self, tray, bus_name, path):
            import dbus
            super().__init__(bus_name, path)
            self.tray = tray

        @dbus.service.method(MENU_IFACE, in_signature="iias",
                             out_signature="q(ia{sv}ia(ii))")
        def GetLayout(self, parentId, recursionDepth, propertyNames):
            import dbus
            pid = int(parentId)
            item = next((m for m in MENU_ITEMS if m[0] == pid), None)
            if pid == 0:
                # top-level menu: list the child item ids
                child_pairs = dbus.Array(
                    [dbus.Struct([dbus.Int32(m[0]), dbus.Int32(0)], signature="ii")
                     for m in MENU_ITEMS], signature="(ii)")
                layout = dbus.Struct(
                    [dbus.Int32(0),
                     dbus.Dictionary({}, signature="sv"),
                     dbus.Int32(len(MENU_ITEMS)),
                     child_pairs],
                    signature="ia{sv}ia(ii)")
                return dbus.Int16(1), layout
            # an item was requested: return its attributes, no children
            m = item if item else (pid, "", None)
            attrs = dbus.Dictionary(
                {"label": dbus.String(m[1]),
                 "type": dbus.String("separator" if m[2] is None else "standard")},
                signature="sv")
            layout = dbus.Struct(
                [dbus.Int32(pid), attrs, dbus.Int32(0),
                 dbus.Array([], signature="(ii)")],
                signature="ia{sv}ia(ii)")
            return dbus.Int16(1), layout

        @dbus.service.method(MENU_IFACE, in_signature="isu")
        def Event(self, itemId, eventId, closureData):
            action = next((a for m, _l, a in MENU_ITEMS if m == int(itemId)), None)
            if action:
                self.tray.event_queue.put(action)
