"""Loopback replay server for an explicitly selected directory of trace files."""

import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from shared_sdk.trace import load_trace

_HTML = Path(__file__).with_name("index.html")


def _traces(directory):
    return {file.name: file for file in sorted(directory.glob("*.json"))
            if file.is_file() and not file.is_symlink() and file.resolve().parent == directory}


def make_server(directory, port=8765):
    directory = Path(directory).resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("Expected a trace directory")
    host = str(ipaddress.IPv4Address(0x7f000001))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Host") not in {
                f"{host}:{self.server.server_port}", f"localhost:{self.server.server_port}"
            }:
                self._send(403, "text/plain", b"Invalid Host")
                return
            route = urlsplit(self.path).path
            if route == "/":
                self._send(200, "text/html; charset=utf-8", _HTML.read_bytes())
            elif route == "/api/traces":
                self._json(200, list(_traces(directory)))
            elif route.startswith("/api/traces/"):
                filename = unquote(route.removeprefix("/api/traces/"))
                file = _traces(directory).get(filename)
                if file is None:
                    self._json(404, {"error": "Trace not found"})
                    return
                try:
                    trace = load_trace(file)
                except (OSError, ValueError, RecursionError):
                    self._json(422, {"error": "Invalid trace"})
                else:
                    self._json(200, trace)
            else:
                self._json(404, {"error": "Route not found"})

        def _json(self, status, payload):
            self._send(status, "application/json", json.dumps(payload).encode("ascii"))

        def _send(self, status, kind, body):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer((host, port), Handler)
