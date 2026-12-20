#!/usr/bin/env python3
"""安装公开工作流命令行，并通过真实 SVG 渲染核验现有流程定义。"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import partial
import hashlib
import html
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from threading import Thread
import traceback


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "agent_architecture_lab/workflow_canvas/example.yaml"
ADDITIONAL_SOURCES = (
    ("conditional-canvas", ROOT / "agent_architecture_lab/workflow_canvas/conditional_branches_example.yaml"),
    ("conditional-orders", ROOT / "examples/conditional_branches/order-routing.yaml"),
    ("human-edit", ROOT / "examples/human_edit_step/notification-workflow.yaml"),
)
MERMAID_VERSION = "12.4.1"
NODE_LINE = re.compile(r'^\s+(node_\d+)\["([^"\n]*)"\]$')
EDGE_LINE = re.compile(r'^\s+(node_\d+)\s+-->(?:\|"([^"|\n]*)"\|)?\s+(node_\d+)\s*$')
MERMAID_ENTITY = re.compile(r"&(?:#\d+|[a-zA-Z][a-zA-Z0-9]*);|#(?:\d+|[a-zA-Z][a-zA-Z0-9]*);")
SVG_EDGE_ID = re.compile(r"(?:.*-)?(?P<edge_id>L_(?P<source>node_\d+)_(?P<target>node_\d+)_\d+)")
REMOVED_ENVIRONMENT_KEYS = {
    "OPENAI_API_KEY", "OPENAI_BASE_URL", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV",
}
LOADER_PROBE = """import importlib.metadata
import json
from pathlib import Path
import site
import sys
import yaml
from agent_architecture_lab.workflow_canvas import engine

sources = [Path(source) for source in sys.argv[1:]]
special = engine.load_workflow(sources[-1])
special_text = '中文 "引号" | 管道 \\\\ 路径 & <tag> [方括号]'
special["name"] = "特殊字符回归：" + special_text
special["nodes"][0]["label"] = special_text
special["edges"][0]["when"] = special_text
sources[-1].write_text(yaml.safe_dump(special, allow_unicode=True, sort_keys=False), encoding="utf-8")
distribution = importlib.metadata.distribution("agent-architecture-lab")
print(json.dumps({
    "executable": sys.executable,
    "prefix": sys.prefix,
    "base_prefix": sys.base_prefix,
    "user_site_enabled": site.ENABLE_USER_SITE,
    "sys_path": sys.path,
    "engine_file": engine.__file__,
    "yaml_file": yaml.__file__,
    "distribution_version": distribution.version,
    "direct_url": json.loads(distribution.read_text("direct_url.json") or "null"),
    "entry_points": [{"name": entry.name, "value": entry.value}
                     for entry in distribution.entry_points
                     if entry.group == "console_scripts"],
    "workflows": [{"source": str(source), "workflow": engine.load_workflow(source)}
                  for source in sources],
}, ensure_ascii=False))
"""
RENDER_GRAPH = """async ({name, graph}) => {
    const { default: mermaid } = await import("/mermaid.esm.min.mjs");
    mermaid.initialize({ startOnLoad: false, securityLevel: "strict" });
    const { svg } = await mermaid.render(`workflow-${name}`, graph);
    document.querySelector("#graphs")?.remove();
    const container = document.createElement("div");
    container.id = "graphs";
    container.innerHTML = svg;
    document.body.append(container);
    const element = container.querySelector("svg");
    const text = label => {
        if (!label) return "";
        const clone = label.cloneNode(true);
        clone.querySelectorAll("br").forEach(item => item.replaceWith("\\n"));
        return clone.textContent;
    };
    const rectangle = item => {
        const bounds = item.getBoundingClientRect();
        return {left: bounds.left, right: bounds.right, top: bounds.top,
                bottom: bounds.bottom, width: bounds.width, height: bounds.height};
    };
    const marker = reference => {
        const identifier = reference?.match(/#([^)"]+)/)?.[1];
        const item = identifier ? document.getElementById(identifier) : null;
        return item ? {id: item.id, tag: item.tagName, orient: item.getAttribute("orient"),
                       pathCount: item.querySelectorAll("path").length} : null;
    };
    return {
        svg,
        bounds: rectangle(element),
        nodes: Array.from(element.querySelectorAll("g.node"), item => ({
            id: item.id,
            alias: item.getAttribute("data-id") || item.id.match(/flowchart-(node_\\d+)-\\d+$/)?.[1],
            label: text(item.querySelector(".nodeLabel")),
            bounds: rectangle(item),
        })),
        edgeLabels: Array.from(element.querySelectorAll("g.edgeLabels > g.edgeLabel"), item => ({
            id: item.getAttribute("data-id") || item.querySelector("[data-id]")?.getAttribute("data-id"),
            label: text(item),
        })),
        edges: Array.from(element.querySelectorAll("path.flowchart-link"), item => {
            const matrix = item.getScreenCTM();
            const start = item.getPointAtLength(0).matrixTransform(matrix);
            const end = item.getPointAtLength(item.getTotalLength()).matrixTransform(matrix);
            return {
                id: item.id,
                markerStart: item.getAttribute("marker-start"),
                markerEnd: item.getAttribute("marker-end"),
                endMarker: marker(item.getAttribute("marker-end")),
                start: {x: start.x, y: start.y},
                end: {x: end.x, y: end.y},
            };
        }),
    };
}"""


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _check(summary, name, condition, message):
    summary["checks"].append({"name": name, "passed": bool(condition)})
    _require(condition, message)


def _isolated_python_command(python, code, *arguments):
    return [python, "-I", "-X", "utf8", "-c", code, *arguments]


def _run(command, cwd, environment, overrides, output_root, commands, label, timeout=120):
    prefix = f"{len(commands) + 1:02d}-{label}"
    log_root = output_root / "commands"
    log_root.mkdir(exist_ok=True)
    record = {
        "argv": [str(part) for part in command],
        "cwd": str(cwd),
        "environment_overrides": overrides,
        "removed_environment_keys": sorted(REMOVED_ENVIRONMENT_KEYS),
        "timeout_seconds": timeout,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "stdout": f"commands/{prefix}.stdout.log",
        "stderr": f"commands/{prefix}.stderr.log",
    }
    commands.append(record)
    _write_json(output_root / "commands.json", commands)
    try:
        completed = subprocess.run(
            record["argv"], cwd=cwd, env=environment, capture_output=True,
            timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        record["error"] = f"{type(error).__name__}: {error}"
        for stream in ("stdout", "stderr"):
            content = getattr(error, stream, None) or b""
            (output_root / record[stream]).write_bytes(content)
        raise
    else:
        record["returncode"] = completed.returncode
        (output_root / record["stdout"]).write_bytes(completed.stdout)
        (output_root / record["stderr"]).write_bytes(completed.stderr)
        _require(
            completed.returncode == 0,
            f"{label} exited with status {completed.returncode}: "
            + (completed.stderr or completed.stdout).decode("utf-8", errors="replace")[-6000:],
        )
        return completed.stdout.decode("utf-8")
    finally:
        record["finished_at"] = datetime.now(timezone.utc).isoformat()
        _write_json(output_root / "commands.json", commands)


def _normal_text(value):
    return " ".join(value.split())


def _node_label(node):
    label = node.get("label")
    label = label.strip() if isinstance(label, str) and label.strip() else node["id"]
    return _normal_text(f'{label}\n{node["id"]} ({node["type"]})')


def _edge_label(edge):
    return _normal_text(" · ".join(
        edge[key] for key in ("when", "input") if edge.get(key)
    ))


def _expected_edges(workflow):
    return Counter(
        (edge["from"], edge["to"], _edge_label(edge)) for edge in workflow.get("edges", [])
    )


def _node_aliases(nodes, workflow):
    expected = {_node_label(node): node["id"] for node in workflow["nodes"]}
    _require(len(nodes) == len(expected), f"Wrong node count: {nodes}")
    aliases = {}
    for alias, label in nodes:
        _require(alias and alias not in aliases, f"Duplicate or missing graph node alias: {alias}")
        identity = expected.get(_normal_text(label))
        _require(identity is not None, f"Unknown node or incorrect node label: {label!r}")
        aliases[alias] = identity
    _require(Counter(aliases.values()) == Counter(expected.values()), "Missing or duplicated workflow nodes")
    return aliases


def _mermaid_value(value):
    def decode_entity(match):
        entity = match.group()
        if entity.startswith("#"):
            entity = "&" + (entity if entity[1].isdigit() else entity[1:])
        return html.unescape(entity)

    return MERMAID_ENTITY.sub(decode_entity, value.replace("<br/>", "\n"))


def _check_mermaid(graph, workflow):
    _require(graph.startswith("flowchart TD\n") and graph.endswith("\n"), "Invalid Mermaid header/newline")
    nodes, edges = [], []
    for line in graph.splitlines()[1:]:
        if not line.strip():
            continue
        node = NODE_LINE.fullmatch(line)
        edge = EDGE_LINE.fullmatch(line)
        if node:
            alias, label = node.groups()
            nodes.append((alias, _mermaid_value(label)))
        elif edge:
            source, label, target = edge.groups()
            edges.append((source, target, _normal_text(_mermaid_value(label or ""))))
        else:
            raise RuntimeError(f"Unexpected Mermaid statement: {line!r}")
    aliases = _node_aliases(nodes, workflow)
    _require(all(source in aliases and target in aliases for source, target, _ in edges),
             "Mermaid edge references an undeclared node")
    actual = Counter((aliases[source], aliases[target], label) for source, target, label in edges)
    _require(actual == _expected_edges(workflow), f"Mermaid edges/branch labels differ from loader: {actual}")
    return {"nodes": len(nodes), "edges": len(edges)}


def _markdown_value(value):
    value = re.sub(r"\\([\\`*_\[\]()#+!{}~\-])", r"\1", value)
    return html.unescape(value.replace("<br/>", "\n"))


def _check_markdown(markdown, graph, workflow, source):
    fences = re.findall(r"^```mermaid\n(.*?)^```[ \t]*$", markdown, re.MULTILINE | re.DOTALL)
    _require(fences == [graph], "Markdown must contain the exported Mermaid graph exactly once")
    title = markdown.splitlines()[0].removeprefix("# 流程定义：")
    _require(_markdown_value(title) == workflow["name"], "Markdown workflow name differs from loader")
    source_lines = [line.removeprefix("源示例：") for line in markdown.splitlines() if line.startswith("源示例：")]
    _require([_markdown_value(line) for line in source_lines] == [source.as_posix()],
             "Markdown source identity differs from the portable source path")
    tables = {}
    section = None
    for line in markdown.splitlines():
        if line.startswith("## "):
            section = line[3:]
            tables[section] = []
        elif line.startswith("| ") and section in {"节点", "连线"}:
            tables[section].append(tuple(_markdown_value(cell.strip()) for cell in line.strip("|").split("|")))
    expected_nodes = [
        (node["id"], node["type"], node.get("label") if isinstance(node.get("label"), str) else "")
        for node in workflow["nodes"]
    ]
    expected_edges = [
        (edge["from"], edge["to"], edge.get("when", ""), edge.get("input", ""))
        for edge in workflow.get("edges", [])
    ]
    _require(tables.get("节点", [])[2:] == expected_nodes, "Markdown node table differs from loader")
    _require(tables.get("连线", [])[2:] == expected_edges, "Markdown edge table differs from loader")


def _distance_to_rectangle(point, bounds):
    horizontal = max(bounds["left"] - point["x"], 0, point["x"] - bounds["right"])
    vertical = max(bounds["top"] - point["y"], 0, point["y"] - bounds["bottom"])
    return (horizontal ** 2 + vertical ** 2) ** 0.5


def _check_svg(result, workflow):
    _require(result["bounds"]["width"] > 0 and result["bounds"]["height"] > 0, "SVG has no visible area")
    aliases = _node_aliases([(node["alias"], node["label"]) for node in result["nodes"]], workflow)
    bounds = {node["alias"]: node["bounds"] for node in result["nodes"]}
    labels = {}
    for label in result["edgeLabels"]:
        if not _normal_text(label["label"]):
            continue
        match = SVG_EDGE_ID.fullmatch(label["id"] or "")
        _require(match is not None, f"Missing or invalid SVG edge label ID: {label}")
        edge_id = match["edge_id"]
        _require(edge_id not in labels, f"Duplicate SVG edge label ID: {label}")
        labels[edge_id] = _normal_text(label["label"])
    actual_edges = []
    used_labels = set()
    for edge in result["edges"]:
        match = SVG_EDGE_ID.fullmatch(edge["id"])
        _require(match is not None, f"Cannot identify rendered SVG edge: {edge}")
        source, target = match.group("source", "target")
        edge_id = match["edge_id"]
        _require(source in aliases and target in aliases, f"SVG edge references a missing node: {edge}")
        label = labels.get(edge_id, "")
        if edge_id in labels:
            used_labels.add(edge_id)
        actual_edges.append((aliases[source], aliases[target], label))
        marker = edge["endMarker"]
        _require(
            not edge["markerStart"] and edge["markerEnd"] and marker
            and marker["tag"].lower() == "marker" and marker["orient"] == "auto"
            and "pointEnd" in marker["id"] and marker["pathCount"] > 0,
            f"SVG edge must have a real forward arrowhead only at its target: {edge}",
        )
        _require(_distance_to_rectangle(edge["start"], bounds[source]) <= 32,
                 f"SVG edge does not begin at its source node: {edge}")
        _require(_distance_to_rectangle(edge["end"], bounds[target]) <= 32,
                 f"SVG arrow does not end at its target node: {edge}")
    _require(used_labels == set(labels), f"Orphaned SVG edge labels: {set(labels) - used_labels}")
    _require(Counter(actual_edges) == _expected_edges(workflow),
             f"SVG directed edges/branch labels differ from loader: {actual_edges}")
    return {"nodes": len(aliases), "edges": len(actual_edges), "forward_arrows": len(actual_edges)}


def _find_browser():
    configured = os.environ.get("CHROME_BIN")
    if configured:
        candidate = Path(configured).expanduser()
        _require(candidate.is_file(), f"CHROME_BIN does not name an existing browser: {candidate}")
        return candidate.resolve()
    cache = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache/ms-playwright"))
    for pattern in (
        "chromium-*/chrome-linux*/chrome", "chromium-*/chrome-win*/chrome.exe",
        "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
    ):
        candidates = sorted(cache.glob(pattern), reverse=True)
        if candidates:
            return candidates[0].resolve()
    for name in ("chromium", "chromium-browser", "google-chrome", "chrome", "msedge"):
        candidate = shutil.which(name)
        if candidate:
            return Path(candidate).resolve()
    raise RuntimeError("No existing Chromium found; set CHROME_BIN or PLAYWRIGHT_BROWSERS_PATH (no browser is downloaded)")


class MermaidFileHandler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".mjs": "text/javascript"}

    def do_GET(self):
        if self.path in {"/", "/favicon.ico"}:
            self.send_response(200 if self.path == "/" else 204)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if self.path == "/":
                self.wfile.write(b"<!doctype html><html><body></body></html>")
            return
        super().do_GET()

    def log_message(self, *args):
        pass


@contextmanager
def _working_directory(path):
    previous = Path.cwd()
    try:
        os.chdir(path)
        yield
    finally:
        os.chdir(previous)


def _render(cases, scratch, environment, overrides, output_root, commands, summary):
    from playwright.sync_api import sync_playwright

    render_root = scratch / "renderer"
    render_root.mkdir()
    node = shutil.which("node")
    npm = shutil.which("npm")
    _require(node and npm, f"Node.js >=22.12.0 and npm are required for Mermaid {MERMAID_VERSION}")
    node_version = _run([node, "--version"], render_root, environment, overrides, output_root, commands, "node-version").strip()
    version = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?", node_version)
    _require(version and tuple(map(int, version.groups())) >= (22, 12, 0), f"Unsupported Node.js: {node_version}")
    npm_version = _run([npm, "--version"], render_root, environment, overrides, output_root, commands, "npm-version").strip()
    browser_path = _find_browser()
    _run(
        [npm, "pack", "--cache", overrides["npm_config_cache"], "--ignore-scripts",
         "--no-update-notifier", "--loglevel=error", f"mermaid@{MERMAID_VERSION}"],
        render_root, environment, overrides, output_root, commands, "npm-pack-mermaid", timeout=300,
    )
    archive_path = render_root / f"mermaid-{MERMAID_VERSION}.tgz"
    with tarfile.open(archive_path, "r:gz") as archive:
        members = [member for member in archive if member.isfile() and member.name.endswith(".mjs") and (
            member.name == "package/dist/mermaid.esm.min.mjs"
            or member.name.startswith("package/dist/chunks/mermaid.esm.min/")
        )]
        for member in members:
            destination = render_root / member.name
            _require(destination.resolve().is_relative_to(render_root), "Unsafe path in Mermaid npm archive")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as source, destination.open("wb") as target:
                shutil.copyfileobj(source, target)
    summary["renderer"] = {
        "mermaid": MERMAID_VERSION, "node": node_version, "npm": npm_version,
        "npm_archive_sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
        "playwright": importlib.metadata.version("playwright"), "browser_executable": str(browser_path),
    }
    errors = []
    rendered = {}
    handler = partial(MermaidFileHandler, directory=str(render_root / "package/dist"))
    try:
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            try:
                browser_overrides = {
                    **overrides, "HOME": str(render_root), "USERPROFILE": str(render_root),
                    "TMPDIR": ".", "TMP": ".", "TEMP": ".",
                }
                summary["renderer"]["browser_environment_overrides"] = browser_overrides
                with _working_directory(render_root), sync_playwright() as playwright, playwright.chromium.launch(
                    executable_path=str(browser_path), env={**environment, **browser_overrides},
                ) as browser:
                    summary["renderer"]["browser_version"] = browser.version
                    page = browser.new_page(viewport={"width": 1600, "height": 1200})
                    page.on("console", lambda message: errors.append(f"console.error: {message.text}")
                            if message.type == "error" else None)
                    page.on("pageerror", lambda error: errors.append(f"pageerror: {error}"))
                    page.on("response", lambda response: errors.append(f"HTTP {response.status}: {response.url}")
                            if response.status >= 400 else None)
                    page.on("requestfailed", lambda request: errors.append(f"requestfailed: {request.url}: {request.failure}"))
                    page.goto(f"http://127.0.0.1:{server.server_port}/")
                    for case in cases:
                        result = page.evaluate(RENDER_GRAPH, {"name": case["name"], "graph": case["graph"]})
                        svg_path = output_root / case["name"] / "workflow.svg"
                        svg_path.write_text(result.pop("svg"), encoding="utf-8")
                        rendered[case["name"]] = result
                        _write_json(output_root / "render-results.json", rendered)
                        counts = _check_svg(result, case["workflow"])
                        summary["sources"][case["name"]]["svg"] = counts
                        _check(summary, f'{case["name"]}:svg', True, "")
                    _check(summary, "zero_browser_errors", not errors, "\n".join(errors))
            finally:
                server.shutdown()
                thread.join(timeout=5)
                _require(not thread.is_alive(), "Mermaid HTTP server did not stop")
    finally:
        _write_json(output_root / "browser-errors.json", errors)


def _copy_source_tree(destination, output_root):
    excluded = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules",
                ".factory-tmp", ".tmp-browser", ".tmp", "build", "dist"}

    def ignored(directory, names):
        return [name for name in names if name in excluded or name.endswith(".egg-info")
                or (Path(directory) / name).resolve() == output_root
                or (Path(directory) / name).resolve() == destination.parent]

    shutil.copytree(ROOT, destination, ignore=ignored)


def _run_smoke(source, output_root, summary):
    commands = []
    with tempfile.TemporaryDirectory(prefix="aflow-", dir=tempfile.gettempdir()) as temporary:
        scratch = Path(temporary).resolve()
        summary["temporary_workspace"] = str(scratch)
        staged_source = scratch / "source"
        _copy_source_tree(staged_source, output_root)
        working = scratch / "outside-repository"
        working.mkdir()
        temporary_files = scratch / "tmp"
        temporary_files.mkdir()
        overrides = {
            "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_CACHE_DIR": str(scratch / "pip-cache"), "XDG_CACHE_HOME": str(scratch / "cache"),
            "TMPDIR": str(temporary_files), "TMP": str(temporary_files), "TEMP": str(temporary_files),
            "npm_config_cache": str(scratch / "npm-cache"), "NODE_COMPILE_CACHE": str(scratch / "node-cache"),
        }
        environment = {key: value for key, value in os.environ.items() if key.upper() not in REMOVED_ENVIRONMENT_KEYS}
        environment.update(overrides)
        venv_root = scratch / "venv"
        _run([sys.executable, "-m", "venv", str(venv_root)], working, environment, overrides,
             output_root, commands, "create-clean-venv")
        binary_root = venv_root / ("Scripts" if os.name == "nt" else "bin")
        python = binary_root / ("python.exe" if os.name == "nt" else "python")
        console = binary_root / ("agent-architecture.exe" if os.name == "nt" else "agent-architecture")
        configuration = (venv_root / "pyvenv.cfg").read_text(encoding="utf-8")
        (output_root / "pyvenv.cfg").write_text(configuration, encoding="utf-8")
        _check(summary, "no_system_site_packages", "include-system-site-packages = false" in configuration.lower(),
               "The test venv must not expose system site-packages")
        _run([python, "-m", "pip", "install", "-e", ".[workflow]"], staged_source, environment,
             overrides, output_root, commands, "install-workflow-extra", timeout=600)
        _check(summary, "installed_console_script", console.is_file(), f"Missing installed console script: {console}")
        _check(summary, "external_cli_working_directory", not working.is_relative_to(ROOT)
               and not working.is_relative_to(staged_source), "CLI working directory must not be in a source checkout")
        cases = []
        for name, original in (("primary", source), *ADDITIONAL_SOURCES,
                               ("special-characters", ADDITIONAL_SOURCES[0][1])):
            original = original.expanduser().resolve()
            case_root = output_root / name
            case_root.mkdir()
            fixture = scratch / "fixtures" / name / original.name
            fixture.parent.mkdir(parents=True)
            contents = original.read_bytes()
            fixture.write_bytes(contents)
            cases.append({"name": name, "source": fixture, "original": original})
        probe = json.loads(_run(
            _isolated_python_command(python, LOADER_PROBE, *(case["source"] for case in cases)), working,
            environment, overrides, output_root, commands, "installed-loader-probe",
        ))
        _write_json(output_root / "installed-loader-probe.json", probe)
        _check(summary, "isolated_installed_loader", Path(probe["prefix"]).resolve() == venv_root
               and probe["prefix"] != probe["base_prefix"] and not probe["user_site_enabled"]
               and Path(probe["engine_file"]).resolve().is_relative_to(staged_source)
               and Path(probe["yaml_file"]).resolve().is_relative_to(venv_root)
               and probe["direct_url"]["dir_info"]["editable"] is True,
               "Workflow loader or PyYAML did not resolve from the isolated installation")
        _check(summary, "registered_console_entry_point", any(
            entry["name"] == "agent-architecture"
            and entry["value"] == "agent_architecture_lab.agent_comparison.__main__:main"
            for entry in probe["entry_points"]
        ), "Installed distribution has no agent-architecture entry point")
        for case, loaded in zip(cases, probe["workflows"], strict=True):
            _require(loaded["source"] == str(case["source"]), "Loader probe source mismatch")
            workflow = loaded["workflow"]
            case["workflow"] = workflow
            case_root = output_root / case["name"]
            original, fixture = case["original"], case["source"]
            contents = fixture.read_bytes()
            (case_root / "source.yaml").write_bytes(contents)
            identity = {
                "original_path": str(original),
                "repository_relative_path": original.relative_to(ROOT).as_posix() if original.is_relative_to(ROOT) else None,
                "original_sha256": hashlib.sha256(original.read_bytes()).hexdigest(),
                "cli_source_path": str(fixture), "retained_source": f'{case["name"]}/source.yaml',
                "sha256": hashlib.sha256(contents).hexdigest(), "bytes": len(contents),
            }
            if case["name"] == "special-characters":
                identity["modified_fields"] = ["name", "nodes[0].label", "edges[0].when"]
            summary["sources"][case["name"]] = identity
            _write_json(case_root / "source-identity.json", identity)
            _write_json(case_root / "loaded-workflow.json", workflow)
            mermaid_path = case_root / "workflow.mmd"
            markdown_path = case_root / "workflow.md"
            _run(
                [console, "export-workflow", case["source"], "--mermaid-output", mermaid_path,
                 "--markdown-output", markdown_path], working, environment, overrides,
                output_root, commands, f'export-{case["name"]}',
            )
            graph = mermaid_path.read_text(encoding="utf-8")
            case["graph"] = graph
            counts = _check_mermaid(graph, workflow)
            _check_markdown(markdown_path.read_text(encoding="utf-8"), graph, workflow, case["source"])
            summary["sources"][case["name"]].update({"workflow_name": workflow["name"], "mermaid": counts})
            _check(summary, f'{case["name"]}:cli_and_markdown', True, "")
        _render(cases, scratch, environment, overrides, output_root, commands, summary)


def _prepare_output_root(requested):
    if requested is None:
        return Path(tempfile.mkdtemp(prefix="architecture-flow-export-", dir=tempfile.gettempdir())).resolve()
    output_root = requested.expanduser().resolve()
    _require(not output_root.exists() or output_root.is_dir(), f"Not an output directory: {output_root}")
    _require(not output_root.exists() or not any(output_root.iterdir()), f"Output directory must be empty: {output_root}")
    output_root.mkdir(parents=True, exist_ok=True)
    return output_root


def _write_manifest(output_root):
    artifacts = []
    for path in sorted(output_root.rglob("*")):
        if path.is_file() and path != output_root / "artifacts-manifest.json":
            contents = path.read_bytes()
            artifacts.append({"path": path.relative_to(output_root).as_posix(), "bytes": len(contents),
                              "sha256": hashlib.sha256(contents).hexdigest()})
    _write_json(output_root / "artifacts-manifest.json", {"artifacts": artifacts})


class ChineseArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)
        self.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")

    def format_usage(self):
        return super().format_usage().replace("usage:", "用法：", 1)

    def format_help(self):
        return super().format_help().replace("usage:", "用法：", 1)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = ChineseArgumentParser(description=__doc__)
    parser._optionals.title = "选项"
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE,
                        metavar="源文件", help="主要工作流 YAML（默认：Workflow Canvas 的 example.yaml）")
    parser.add_argument("--output-dir", type=Path,
                        metavar="产物目录", help="在空目录中保留源文件、命令、Mermaid、Markdown、SVG 和核验记录")
    args = parser.parse_args(argv)
    try:
        output_root = _prepare_output_root(args.output_dir)
    except (OSError, RuntimeError) as error:
        print(f"工作流定义导出烟雾测试失败：{error}", file=sys.stderr)
        return 1
    summary = {
        "status": "failed", "started_at": datetime.now(timezone.utc).isoformat(),
        "effective_tmpdir": str(Path(tempfile.gettempdir()).resolve()),
        "sources": {}, "checks": [], "artifact_manifest": "artifacts-manifest.json",
        "model_calls": "none; only load_workflow and the static export-workflow command are invoked",
    }
    try:
        _run_smoke(args.source, output_root, summary)
        summary["status"] = "passed"
        print("通过：已安装的工作流命令、加载器对照的 Mermaid/Markdown，以及 SVG 的全部节点、标签和正向箭头")
        return 0
    except Exception as error:
        summary["error"] = f"{type(error).__name__}: {error}"
        (output_root / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
        print(f'工作流定义导出烟雾测试失败：{summary["error"]}', file=sys.stderr)
        return 1
    finally:
        summary["finished_at"] = datetime.now(timezone.utc).isoformat()
        summary["temporary_workspace_removed"] = not Path(summary.get("temporary_workspace", output_root)).exists()
        _write_json(output_root / "summary.json", summary)
        _write_manifest(output_root)
        print(f"验证产物已保存至：{output_root}")


if __name__ == "__main__":
    raise SystemExit(main())
