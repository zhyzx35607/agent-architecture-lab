"""Loopback comparison workspace and replay server for local agent runs."""

import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from shared_sdk.trace import load_trace

_HTML = Path(__file__).with_name("index.html")
_WORKSPACE = Path(__file__).resolve().parents[1] / "agent_architecture_lab" / "agent_comparison" / "workspace.html"
_MAX_REQUEST_BYTES = 1024 * 1024


def _traces(directory):
    traces = {}
    for file in sorted(directory.rglob("*.json")):
        if not file.is_file() or file.is_symlink():
            continue
        relative_path = file.relative_to(directory)
        ancestors = (directory.joinpath(*relative_path.parts[:index])
                     for index in range(1, len(relative_path.parts)))
        if any(parent.is_symlink() for parent in ancestors):
            continue
        try:
            resolved = file.resolve(strict=True)
            if not resolved.is_relative_to(directory):
                continue
            load_trace(resolved)
        except (OSError, ValueError, RecursionError, RuntimeError):
            continue
        traces[relative_path.as_posix()] = resolved
    return traces


def _trace_file(directory, filename):
    if not filename or "\\" in filename or not filename.endswith(".json"):
        return None
    parts = filename.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return None
    file = directory.joinpath(*parts)
    ancestors = (directory.joinpath(*parts[:index]) for index in range(1, len(parts)))
    try:
        if (any(parent.is_symlink() for parent in ancestors) or file.is_symlink()
                or not file.is_file()):
            return None
        resolved = file.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None
    return resolved if resolved.is_relative_to(directory) else None


def _comparison_runs(directory):
    runs = []
    for trace_name, trace_file in _traces(directory).items():
        try:
            trace = load_trace(trace_file)
        except (OSError, ValueError, RecursionError):
            continue

        stats = {}
        stats_file = trace_file.with_name("stats.json")
        if not stats_file.is_symlink() and stats_file.is_file():
            try:
                recorded_stats = json.loads(stats_file.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError, RecursionError):
                recorded_stats = None
            if isinstance(recorded_stats, dict):
                stats = recorded_stats

        trace_path = Path(trace_name)
        run_name = trace_path.parent.as_posix() if trace_path.parent != Path(".") else trace_path.stem
        runs.append({
            "name": run_name,
            "architecture": trace["architecture"],
            "trace": trace_name,
            "stats": stats,
        })
    return runs


def make_server(directory, port=8765, workspace=None):
    directory = Path(directory).resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("Expected a trace directory")
    workspace = Path(workspace or Path(__file__).resolve().parents[1]).resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("Expected a workspace directory")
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
                self._send(200, "text/html; charset=utf-8", _comparison_page())
            elif route == "/comparison":
                self._send(200, "text/html; charset=utf-8", _comparison_page())
            elif route == "/replay":
                self._send(200, "text/html; charset=utf-8", _HTML.read_bytes())
            elif route == "/replay/compare":
                self._send(200, "text/html; charset=utf-8", _HTML.read_bytes())
            elif route == "/api/comparison/personas":
                try:
                    from agent_architecture_lab.agent_comparison.core import load_personas

                    personas = [{"name": persona["name"], "description": persona["description"]}
                                for persona in load_personas()]
                except (ImportError, OSError, ValueError) as exc:
                    self._json(500, {"error": f"Could not load personas: {exc}"})
                else:
                    self._json(200, personas)
            elif route == "/api/workspace/file":
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                paths = query.get("path", [])
                if len(paths) != 1 or not paths[0]:
                    self._json(400, {"error": "Expected one module path"})
                    return
                try:
                    from agent_architecture_lab.module_map import analyze_modules

                    relative_path = paths[0]
                    modules = {node["path"] for node in analyze_modules(workspace)["nodes"]}
                    if relative_path not in modules:
                        self._json(404, {"error": "Module not found"})
                        return
                    file = (workspace / relative_path).resolve(strict=True)
                    if not file.is_relative_to(workspace) or not file.is_file():
                        self._json(404, {"error": "Module not found"})
                        return
                    if file.stat().st_size > 256 * 1024:
                        self._json(413, {"error": "Module exceeds the 256 KiB read limit"})
                        return
                    source = file.read_text(encoding="utf-8")
                except (ImportError, OSError, UnicodeError, ValueError) as exc:
                    self._json(404, {"error": str(exc) or "Module not found"})
                else:
                    self._json(200, {"path": relative_path, "source": source})
            elif route == "/api/traces":
                self._json(200, list(_traces(directory)))
            elif route == "/api/comparison/runs":
                self._json(200, _comparison_runs(directory))
            elif route.startswith("/api/traces/"):
                filename = unquote(route.removeprefix("/api/traces/"))
                file = _trace_file(directory, filename)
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

        def do_POST(self):
            if self.headers.get("Host") not in {
                f"{host}:{self.server.server_port}", f"localhost:{self.server.server_port}"
            }:
                self._send(403, "text/plain", b"Invalid Host")
                return
            route = urlsplit(self.path).path
            if route not in {
                "/api/comparison/run",
                "/api/comparison/export/markdown",
                "/api/comparison/export/mermaid",
            }:
                self._json(404, {"error": "Route not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > _MAX_REQUEST_BYTES:
                    raise ValueError("Request body must be between 1 byte and 1 MiB")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("Expected a JSON object")
            except (ValueError, json.JSONDecodeError):
                self._json(400, {"error": "Invalid JSON request"})
                return
            if route == "/api/comparison/run":
                try:
                    from agent_architecture_lab.agent_comparison.core import run_comparison, write_report

                    report = run_comparison(
                        payload.get("task"), payload.get("persona_names"),
                        context=payload.get("context"), timeout=payload.get("timeout", 30),
                        max_tool_calls=payload.get("max_tool_calls", 10),
                        workspace=workspace,
                        output_dir=directory / "comparisons",
                    )
                    write_report(report, directory / "comparisons")
                except (ImportError, OSError, ValueError, TypeError) as exc:
                    self._json(400, {"error": str(exc)})
                else:
                    self._json(200, report)
            else:
                try:
                    from agent_architecture_lab.agent_comparison.core import (
                        export_markdown,
                        export_mermaid,
                        write_report,
                    )

                    report = payload.get("report")
                    if not isinstance(report, dict):
                        raise ValueError("Expected a comparison report")
                    if route.endswith("/markdown"):
                        rendered = export_markdown(report)
                        content_type = "text/markdown; charset=utf-8"
                    else:
                        rendered = export_mermaid(report)
                        content_type = "text/plain; charset=utf-8"
                    write_report(report, directory / "comparisons")
                except (ImportError, ValueError, TypeError) as exc:
                    self._json(400, {"error": str(exc)})
                else:
                    self._send(200, content_type, rendered.encode("utf-8"))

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
                             "img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer((host, port), Handler)


def _comparison_page():
    page = _WORKSPACE.read_text(encoding="utf-8")
    return page.replace(
        '<a href="/replay">Open trace replay</a>',
        '<a href="/replay">Agent Architecture Lab Replay</a>',
    ).encode("utf-8")
