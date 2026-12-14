"""Local browser bridge: a 127.0.0.1-only HTTP listener that browser
extensions POST new download URLs to.

    POST /download   {"url": ..., "filename": ..., "save_dir": ...,
                      "connections": ..., "limit_kbps": ...}
    GET  /health     -> {"ok": true}

The server binds to the loopback address only, so no network interface is
exposed. ``on_download(payload)`` is called on the receiving thread and must
return a JSON-serialisable dict that is sent back to the browser.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_PORT = 55510


class _Handler(BaseHTTPRequestHandler):
    bridge = None          # set on the class before the server starts

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/download":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict) or not payload.get("url"):
                raise ValueError("missing 'url'")
        except (ValueError, json.JSONDecodeError) as e:
            self._json(400, {"error": f"bad request: {e}"})
            return
        try:
            result = self.bridge.on_download(payload) or {}
        except Exception as e:                       # noqa: BLE001
            self._json(500, {"error": str(e)})
            return
        self._json(200, {"ok": True, **result})


class Bridge:
    """Owns the listener; ``start()`` may pick an ephemeral port (port=0)."""

    def __init__(self, on_download, port=DEFAULT_PORT):
        self.on_download = on_download
        self._requested_port = port
        self._server = None
        self._thread = None

    @property
    def port(self):
        return self._server.server_address[1] if self._server else None

    def start(self):
        if self._server is not None:
            return self.port
        _Handler.bridge = self
        self._server = ThreadingHTTPServer(("127.0.0.1", self._requested_port),
                                           _Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        daemon=True)
        self._thread.start()
        return self.port

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
            self._thread = None
