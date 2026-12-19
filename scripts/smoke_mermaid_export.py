"""Exercise real CLI and HTTP Mermaid exports and retain rendered SVG artifacts."""

import argparse
from contextlib import chdir
from functools import partial
from http.client import HTTPConnection
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from shutil import which
import subprocess
import sys
import tarfile
import tempfile
from threading import Thread
import traceback

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


GROUP_LINE = re.compile(
    r'^\s{4}subgraph (module_group_[A-Za-z0-9_]+)\["([^"\n]*)"\]$'
)
NODE_LINE = re.compile(r'^( {4}| {8})(module_\d+)\["([^"\n]*)"\]$')
END_LINE = re.compile(r'^\s{4}end$')
COMMENT_LINE = re.compile(r'^\s{4}%%(?: .*)?$')
EDGE_LINE = re.compile(r"^\s{4}(module_\d+)\s+-->\s+(module_\d+)\s*$")
SVG_EDGE_ID = re.compile(r"L_(module_\d+)_(module_\d+)_\d+")
TASK = "检查示例项目的 Python 模块和导入关系。"
CONTEXT = "使用临时项目目录作为分析工作区。"


def escape_label(value):
    return (value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def post_json(connection, route, payload):
    connection.request(
        "POST",
        route,
        json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        {"Content-Type": "application/json; charset=utf-8"},
    )
    response = connection.getresponse()
    body = response.read()
    return response, body


def check_mermaid(text, module_map):
    assert text.splitlines()[0] in {
        "flowchart TB",
        "flowchart TD",
        "flowchart BT",
        "flowchart RL",
        "flowchart LR",
    }, text
    assert text.endswith("\n"), "Mermaid output should end with a newline"
    assert "```" not in text, "Mermaid output should not have Markdown fences"

    node_lines = []
    edge_lines = []
    groups = []
    current_group = None
    for line in text.splitlines()[1:]:
        if not line.strip():
            continue
        if COMMENT_LINE.fullmatch(line):
            continue
        group_match = GROUP_LINE.fullmatch(line)
        if group_match:
            assert current_group is None, f"Nested Mermaid subgraph: {line!r}"
            group_id, label = group_match.groups()
            assert all(group_id != group["id"] for group in groups), groups
            current_group = {"id": group_id, "label": label, "nodes": []}
            groups.append(current_group)
            continue
        if END_LINE.fullmatch(line):
            assert current_group is not None, "Mermaid subgraph end without a subgraph"
            current_group = None
            continue
        node_match = NODE_LINE.fullmatch(line)
        if node_match:
            indent, node_id, label = node_match.groups()
            expected_indent = "        " if current_group is not None else "    "
            assert indent == expected_indent, f"Unexpected node indentation: {line!r}"
            node_lines.append((node_id, label))
            if current_group is not None:
                current_group["nodes"].append(node_id)
            continue
        edge_match = EDGE_LINE.fullmatch(line)
        assert edge_match and current_group is None, f"Unrecognized Mermaid statement: {line!r}"
        edge_lines.append(edge_match.groups())
    assert current_group is None, "Mermaid subgraph is missing an end"

    nodes = sorted(module_map["nodes"], key=lambda node: (node["id"], node["path"]))
    expected_labels = {
        f"module_{index}": f'{escape_label(node["id"])}<br/>{escape_label(node["path"])}'
        for index, node in enumerate(nodes)
    }
    assert dict(node_lines) == expected_labels, node_lines
    assert len(node_lines) == len(nodes), node_lines
    assert len({node_id for node_id, _ in node_lines}) == len(nodes), node_lines

    node_ids = {node_id for node_id, _ in node_lines}
    module_ids = {node["id"]: f"module_{index}" for index, node in enumerate(nodes)}
    assert node_ids == set(module_ids.values()), node_lines

    def group_prefix(module_id):
        prefix = module_id.split(".", 1)[0]
        return prefix or "root"

    expected_groups = {}
    for node in nodes:
        prefix = group_prefix(node["id"])
        expected_groups.setdefault(prefix, []).append(module_ids[node["id"]])
    expected_group_order = sorted(expected_groups)
    assert [group["label"] for group in groups] == [
        escape_label(prefix) for prefix in expected_group_order
    ], groups
    assert len(groups) == len(expected_groups), groups
    for group, prefix in zip(groups, expected_group_order):
        assert group["nodes"] == expected_groups[prefix], group

    expected_edges = {
        (module_ids[edge["source"]], module_ids[edge["target"]])
        for edge in module_map["edges"]
    }
    assert set(edge_lines) == expected_edges, edge_lines
    assert all(source in node_ids and target in node_ids for source, target in edge_lines)
    assert len(edge_lines) == len(module_map["edges"]), edge_lines


def exercise_export(connection, report):
    response, body = post_json(
        connection,
        "/api/comparison/export/mermaid",
        {"report": report},
    )
    assert response.status == 200, body.decode("utf-8", errors="replace")
    assert response.getheader("Content-Type", "").startswith("text/plain"), response.getheader(
        "Content-Type"
    )
    return body.decode("utf-8")


def exercise_cli(project, output_root):
    from agent_architecture_lab.agent_comparison.core import export_mermaid

    report_directory = output_root / "cli-comparisons"
    mermaid_path = output_root / "exports" / "shop-map.mmd"
    command = [
        sys.executable,
        "-X",
        "utf8",
        "-u",
        "-m",
        "agent_architecture_lab.agent_comparison",
        "run",
        "--task",
        TASK,
        "--personas",
        "architecture_mapper",
        "code_scout",
        "--context",
        CONTEXT,
        "--workspace",
        str(project),
        "--timeout",
        "30",
        "--max-tool-calls",
        "10",
        "--output-dir",
        str(report_directory),
        "--mermaid-output",
        str(mermaid_path),
        "--json",
    ]
    environment = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    completed = subprocess.run(
        command,
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    (output_root / "cli.stdout.txt").write_text(completed.stdout, encoding="utf-8")
    (output_root / "cli.stderr.txt").write_text(completed.stderr, encoding="utf-8")
    assert completed.returncode == 0, completed.stderr or completed.stdout
    report = json.loads(completed.stdout)
    assert all(agent["status"] == "complete" for agent in report["agents"]), report["agents"]
    assert report["task"] == TASK and report["context"] == CONTEXT, report

    graph = mermaid_path.read_text(encoding="utf-8")
    assert graph == export_mermaid(report["module_map"])
    json_path = report_directory / f'{report["id"]}.json'
    markdown_path = report_directory / f'{report["id"]}.md'
    assert json.loads(json_path.read_text(encoding="utf-8")) == report
    assert markdown_path.is_file()
    return report, graph


class MermaidFileHandler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".mjs": "text/javascript"}

    def do_GET(self):
        if self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        super().do_GET()

    def log_request(self, *args):
        pass


def collect_browser_errors(page):
    errors = []
    page.on("console", lambda message: errors.append(f"console.error: {message.text}")
            if message.type == "error" else None)
    page.on("pageerror", lambda error: errors.append(f"pageerror: {error}"))
    page.on("response", lambda response: errors.append(f"HTTP {response.status}: {response.url}")
            if response.status >= 400 else None)
    page.on("requestfailed", lambda request: errors.append(
        f"requestfailed: {request.url}: {request.failure}"
    ))
    return errors


def render_with_mermaid(graphs, module_map, output_root):
    from playwright.sync_api import sync_playwright
    from scripts.smoke_module_map import find_browser

    node = which("node")
    if node is None:
        raise RuntimeError("Node.js 22.12.0 or newer is required for Mermaid 12.4.1")
    node_version = subprocess.run(
        [node, "--version"], capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout.strip()
    version_match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?", node_version)
    if version_match is None or tuple(map(int, version_match.groups())) < (22, 12, 0):
        raise RuntimeError(f"Mermaid 12.4.1 requires Node.js 22.12.0 or newer, found {node_version}")

    npm = which("npm")
    if npm is None:
        raise RuntimeError("npm is required to fetch Mermaid 12.4.1")
    browser_path = str(Path(find_browser()).resolve())
    with tempfile.TemporaryDirectory(prefix="mermaid-renderer-") as temporary:
        render_root = Path(temporary).resolve()
        environment = dict(os.environ)
        environment.update({
            "TMPDIR": str(render_root),
            "TMP": str(render_root),
            "TEMP": str(render_root),
            "npm_config_cache": str(render_root / "npm-cache"),
            "NODE_COMPILE_CACHE": str(render_root / "node-cache"),
        })
        subprocess.run(
            [
                npm,
                "pack",
                "--cache",
                str(render_root / "npm-cache"),
                "--ignore-scripts",
                "--no-update-notifier",
                "--loglevel=error",
                "mermaid@12.4.1",
            ],
            cwd=render_root,
            env=environment,
            stdout=subprocess.DEVNULL,
            timeout=300,
            check=True,
        )
        with tarfile.open(render_root / "mermaid-12.4.1.tgz", "r:gz") as archive:
            browser_modules = (
                entry for entry in archive
                if entry.name.endswith(".mjs") and (
                    entry.name == "package/dist/mermaid.esm.min.mjs"
                    or entry.name.startswith("package/dist/chunks/mermaid.esm.min/")
                )
            )
            archive.extractall(render_root, members=browser_modules, filter="data")

        handler = partial(MermaidFileHandler, directory=render_root / "package" / "dist")
        nodes = sorted(module_map["nodes"], key=lambda node: (node["id"], node["path"]))
        module_ids = {node["id"]: f"module_{index}" for index, node in enumerate(nodes)}
        expected_labels = sorted(f'{node["id"]}{node["path"]}' for node in nodes)
        expected_edges = sorted(
            (module_ids[edge["source"]], module_ids[edge["target"]])
            for edge in module_map["edges"]
        )
        errors = []
        rendered = {}
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            try:
                browser_environment = dict(
                    environment,
                    TMPDIR=".", TMP=".", TEMP=".",
                    HOME=str(render_root), USERPROFILE=str(render_root),
                )
                with chdir(render_root), sync_playwright() as playwright, playwright.chromium.launch(
                    executable_path=browser_path, env=browser_environment,
                ) as browser:
                    page = browser.new_page()
                    errors = collect_browser_errors(page)
                    page.goto(f"http://127.0.0.1:{server.server_port}/")
                    for name, graph in graphs.items():
                        result = page.evaluate(
                            """async ({name, graph}) => {
                                const { default: mermaid } = await import("/mermaid.esm.min.mjs");
                                mermaid.initialize({ startOnLoad: false, securityLevel: "strict" });
                                const { svg } = await mermaid.render(`smoke-${name}`, graph);
                                const container = document.createElement("div");
                                container.innerHTML = svg;
                                document.body.append(container);
                                const element = container.querySelector("svg");
                                const { width, height } = element.getBoundingClientRect();
                                return {
                                    svg,
                                    width,
                                    height,
                                    labels: Array.from(element.querySelectorAll("g.node .nodeLabel"),
                                                       label => label.textContent),
                                    edges: Array.from(element.querySelectorAll("path.flowchart-link"),
                                                      edge => ({
                                                          id: edge.id,
                                                          markerStart: edge.getAttribute("marker-start"),
                                                          markerEnd: edge.getAttribute("marker-end"),
                                                      })),
                                };
                            }""",
                            {"name": name, "graph": graph},
                        )
                        svg_path = output_root / (
                            "architecture.svg" if name == "http" else "cli-architecture.svg"
                        )
                        svg_path.write_text(result.pop("svg"), encoding="utf-8")
                        rendered[name] = {**result, "svg_path": str(svg_path)}
                        (output_root / "render-results.json").write_text(
                            json.dumps(rendered, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                        )
                        assert result["width"] > 0 and result["height"] > 0, (name, result)
                        assert sorted(result["labels"]) == expected_labels, (name, result)
                        assert len(result["edges"]) == len(module_map["edges"]), (name, result)
                        rendered_edges = []
                        for edge in result["edges"]:
                            match = SVG_EDGE_ID.fullmatch(
                                edge["id"].removeprefix(f"smoke-{name}-")
                            )
                            assert match, (name, edge)
                            rendered_edges.append(match.groups())
                            assert edge["markerEnd"] and not edge["markerStart"], (name, edge)
                        assert sorted(rendered_edges) == expected_edges, (name, result)
                    assert not errors, "\n".join(errors)
            finally:
                (output_root / "browser-errors.json").write_text(
                    json.dumps(errors, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                )
                server.shutdown()
                thread.join(timeout=5)
                assert not thread.is_alive(), "Mermaid renderer HTTP server did not stop"
        return rendered


def run_smoke(root):
    sys.path.insert(0, str(REPOSITORY_ROOT))
    from replay_viewer import make_server

    project = root / "中文 项目"
    package = project / "src/shop"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "checkout.py").write_text("from .prices import PRICE\n", encoding="utf-8")
    (package / "prices.py").write_text(
        "from .offers import DEAL\nPRICE = 10\n", encoding="utf-8"
    )
    (package / "offers.py").write_text("DEAL = 10\n", encoding="utf-8")
    (package / "amp&label.py").write_text("VALUE = 1\n", encoding="utf-8")
    traces = root / "traces"
    traces.mkdir(exist_ok=True)

    with make_server(traces, port=0, workspace=project) as server:
        thread = Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        thread.start()
        try:
            connection = HTTPConnection(*server.server_address, timeout=45)
            try:
                response, body = post_json(
                    connection,
                    "/api/comparison/run",
                    {
                        "task": TASK,
                        "persona_names": ["architecture_mapper", "code_scout"],
                        "context": CONTEXT,
                        "timeout": 30,
                        "max_tool_calls": 10,
                    },
                )
                assert response.status == 200, body.decode("utf-8", errors="replace")
                report = json.loads(body)
                (root / "report.json").write_text(
                    json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                )
                assert [agent["name"] for agent in report["agents"]] == [
                    "architecture_mapper",
                    "code_scout",
                ]
                assert all(agent["status"] == "complete" for agent in report["agents"]), report[
                    "agents"
                ]
                assert report["task"] == TASK and report["context"] == CONTEXT, report
                assert {node["id"] for node in report["module_map"]["nodes"]} == {
                    "shop",
                    "shop.checkout",
                    "shop.offers",
                    "shop.prices",
                    "shop.amp&label",
                }
                assert {
                    (edge["source"], edge["target"])
                    for edge in report["module_map"]["edges"]
                } == {
                    ("shop.checkout", "shop.prices"),
                    ("shop.prices", "shop.offers"),
                }

                first = exercise_export(connection, report)
                (root / "comparison.mmd").write_text(first, encoding="utf-8")
                second = exercise_export(connection, report)
                assert first == second, "Repeated Mermaid export should be deterministic"
                check_mermaid(first, report["module_map"])
                assert "shop.amp&amp;label" in first

                saved = traces / "comparisons"
                assert json.loads(
                    (saved / f'{report["id"]}.json').read_text(encoding="utf-8")
                ) == report
                assert (saved / f'{report["id"]}.md').is_file()
                print("PASS HTTP comparison, UTF-8 requests, deterministic export and saved reports")

                cli_report, cli_graph = exercise_cli(project, root)
                assert cli_report["module_map"] == report["module_map"]
                assert cli_graph == first, "CLI and HTTP exports should match"
                check_mermaid(cli_graph, cli_report["module_map"])
                print("PASS real CLI comparison, UTF-8 output and matching Mermaid export")
            finally:
                connection.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive(), "HTTP server did not stop"

    rendered = render_with_mermaid({"http": first, "cli": cli_graph}, report["module_map"], root)
    print("PASS Mermaid 12.4.1 SVG rendering: all nodes, all directed edges, zero browser errors")
    return {
        "status": "passed",
        "node_count": len(report["module_map"]["nodes"]),
        "edge_count": len(report["module_map"]["edges"]),
        "browser_errors": [],
        "renders": rendered,
    }


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir", type=Path,
        help="Retain Mermaid, SVG, reports and logs here (default: a retained system temporary directory)",
    )
    args = parser.parse_args(argv)
    try:
        root = (
            args.output_dir.expanduser().resolve() if args.output_dir is not None
            else Path(tempfile.mkdtemp(prefix="architecture-export-")).resolve()
        )
        root.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"Mermaid export smoke failed: {error}", file=sys.stderr)
        return 1

    summary = {"status": "failed"}
    try:
        summary = run_smoke(root)
    except Exception as error:
        summary["error"] = f"{type(error).__name__}: {error}"
        (root / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
        print(f'Mermaid export smoke failed: {summary["error"]}', file=sys.stderr)
        return 1
    else:
        print("Mermaid 导出烟测通过：HTTP 与 CLI 比较、报告保存及 Mermaid 12.4.1 SVG 渲染。")
        print("console.error、pageerror、HTTP 4xx/5xx 和请求失败均为 0。")
        return 0
    finally:
        (root / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        print(f"Artifacts saved to {root}")
        for filename in ("comparison.mmd", "architecture.svg", "report.json", "summary.json"):
            if (root / filename).is_file():
                print(f"  {filename}: {root / filename}")


if __name__ == "__main__":
    raise SystemExit(main())
