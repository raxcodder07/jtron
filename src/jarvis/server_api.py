"""Localhost-only (127.0.0.1) JSON API server guarded by OpenUltron phone_link & owner_lock."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from jarvis import __version__, owner_lock
from jarvis.tools import phone_link
from jarvis.tools.system import get_system_snapshot

DEFAULT_PORT = 8765


class LocalAPIServer:
    """Zero-dependency 127.0.0.1 HTTP API mirroring OpenUltron's local server."""

    def __init__(self, *, host: str = "127.0.0.1", port: int = DEFAULT_PORT, chat_callback=None) -> None:
        # Strictly bind to loopback only (OpenUltron privacy rule)
        self.host = "127.0.0.1" if host not in ("127.0.0.1", "localhost") else host
        self.port = port
        self._chat_callback = chat_callback
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._server is not None

    def start(self) -> tuple[bool, str]:
        if self.running:
            return True, f"Local API already running on http://{self.host}:{self.port}"
        cb = self._chat_callback

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # silence stderr
                return

            def _send(self, code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self) -> bool:
                hdrs = {k.lower(): v for k, v in self.headers.items()}
                if phone_link.is_local(hdrs):
                    return True
                return phone_link.verify(hdrs.get(phone_link.HEADER))

            def do_GET(self) -> None:
                if not self._authorized():
                    self._send(403, {"error": "Phone not paired"})
                    return
                if self.path == "/health":
                    self._send(200, {"ok": True, "version": __version__, "owner_locked": owner_lock.locked()})
                    return
                if self.path == "/status":
                    snap = get_system_snapshot(check_network=False)
                    self._send(
                        200,
                        {
                            "cpu_percent": snap.cpu_percent,
                            "ram_used_gb": snap.ram_used_gb,
                            "ram_total_gb": snap.ram_total_gb,
                            "disk_percent": snap.disk_percent,
                            "phone_paired": phone_link.paired(),
                        },
                    )
                    return
                self._send(404, {"error": "Not found"})

            def do_POST(self) -> None:
                if not self._authorized():
                    self._send(403, {"error": "Phone not paired"})
                    return
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length > 65536:
                    self._send(413, {"error": "Payload too large"})
                    return
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    self._send(400, {"error": "Invalid JSON"})
                    return
                if self.path == "/chat":
                    msg = str(data.get("message", "")).strip()
                    if not msg:
                        self._send(400, {"error": "Missing message"})
                        return
                    if cb is None:
                        self._send(503, {"error": "Chat handler not attached"})
                        return
                    try:
                        reply = cb(msg)
                        if asyncio.iscoroutine(reply):
                            reply = asyncio.run(reply)
                        self._send(200, {"reply": str(reply)})
                    except Exception as exc:
                        self._send(500, {"error": str(exc)})
                    return
                self._send(404, {"error": "Not found"})

        try:
            self._server = ThreadingHTTPServer((self.host, self.port), Handler)
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            return True, f"Local API listening on http://{self.host}:{self.port} (127.0.0.1 only, phone-link guarded)"
        except OSError as exc:
            self._server = None
            return False, f"Could not bind {self.host}:{self.port}: {exc}"

    def stop(self) -> tuple[bool, str]:
        if not self._server:
            return True, "Local API is not running."
        try:
            self._server.shutdown()
            self._server.server_close()
        finally:
            self._server = None
            self._thread = None
        return True, "Local API stopped."
