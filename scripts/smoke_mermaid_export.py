"""Exercise CLI and HTTP comparison exports and render the Mermaid graphs."""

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
from tempfile import TemporaryDirectory
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_architecture_lab.agent_comparison.core import export_mermaid
from replay_viewer import make_server


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


NODE_LINE = re.compile(r'^\s{4}(module_\d+)\["([^"\n]*)"\]$')
EDGE_LINE = re.compile(r"^\s{4}(module_\d+)\s+-->\s+(module_\d+)\s*$")


def escape_label(value):
    return (value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def post_json(connection, route, payload):
    connection.request(
        "POST",
        route,
        json.dumps(payload, ensure_ascii=False),
        {"Content-Type": "application/json"},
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
    for line in text.splitlines()[1:]:
        if not line.strip():
            continue
        node_match = NODE_LINE.fullmatch(line)
        if node_match:
            node_lines.append(node_match.groups())
            continue
        edge_match = EDGE_LINE.fullmatch(line)
        assert edge_match, f"Unrecognized Mermaid statement: {line!r}"
        edge_lines.append(edge_match.groups())

    nodes = sorted(module_map["nodes"], key=lambda node: (node["id"], node["path"]))
    expected_labels = [
        f'{escape_label(node["id"])}<br/>{escape_label(node["path"])}'
        for node in nodes
    ]
    assert [label for _, label in node_lines] == expected_labels, node_lines
    assert len({node_id for node_id, _ in node_lines}) == len(nodes), node_lines

    node_ids = {node_id for node_id, _ in node_lines}
    module_ids = {node["id"]: f"module_{index}" for index, node in enumerate(nodes)}
    assert node_ids == set(module_ids.values()), node_lines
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
    report_directory = output_root / "cli-comparisons"
    mermaid_path = output_root / "exports" / "shop-map.mmd"
    command = [
        sys.executable,
        "-m",
        "agent_architecture_lab.agent_comparison",
        "run",
        "--task",
        "Inspect this sample project's Python modules and imports.",
        "--personas",
        "architecture_mapper",
        "code_scout",
        "--context",
        "Use the temporary project as the analysis workspace.",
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
    completed = subprocess.run(
        command,
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    report = json.loads(completed.stdout)
    assert all(agent["status"] == "complete" for agent in report["agents"]), report["agents"]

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
            if response.status >= 500 else None)
    return errors


def render_with_mermaid(graphs, module_map, temporary_root):
    from playwright.sync_api import sync_playwright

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
    render_root = temporary_root / "mermaid-renderer"
    render_root.mkdir()
    subprocess.run(
        [
            npm,
            "pack",
            "--cache",
            "npm-cache",
            "--ignore-scripts",
            "--no-update-notifier",
            "--loglevel=error",
            "mermaid@12.4.1",
        ],
        cwd=render_root,
        stdout=subprocess.DEVNULL,
        timeout=120,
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
    expected_labels = sorted(f'{node["id"]}{node["path"]}' for node in module_map["nodes"])
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright, playwright.chromium.launch(
                executable_path=os.environ.get("CHROME_BIN") or None,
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
                                width,
                                height,
                                labels: Array.from(element.querySelectorAll("g.node .nodeLabel"),
                                                   label => label.textContent),
                                edges: element.querySelectorAll("path.flowchart-link").length,
                            };
                        }""",
                        {"name": name, "graph": graph},
                    )
                    assert result["width"] > 0 and result["height"] > 0, (name, result)
                    assert sorted(result["labels"]) == expected_labels, (name, result)
                    assert result["edges"] == len(module_map["edges"]), (name, result)
                assert not errors, "\n".join(errors)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive(), "Mermaid renderer HTTP server did not stop"


def main():
    with TemporaryDirectory(prefix="mermaid-export-", dir=os.environ.get("TMPDIR")) as temporary:
        root = Path(temporary)
        project = root / "project"
        package = project / "src/shop"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "checkout.py").write_text(
            "from .prices import PRICE\n", encoding="utf-8"
        )
        (package / "prices.py").write_text(
            "from .offers import DEAL\nPRICE = 10\n", encoding="utf-8"
        )
        (package / "offers.py").write_text("DEAL = 10\n", encoding="utf-8")
        (package / "amp&label.py").write_text("VALUE = 1\n", encoding="utf-8")
        traces = root / "traces"
        traces.mkdir()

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
                            "task": "Inspect this sample project's Python modules and imports.",
                            "persona_names": ["architecture_mapper", "code_scout"],
                            "context": "Use the temporary project as the analysis workspace.",
                            "timeout": 30,
                            "max_tool_calls": 10,
                        },
                    )
                    assert response.status == 200, body.decode("utf-8", errors="replace")
                    report = json.loads(body)
                    assert [agent["name"] for agent in report["agents"]] == [
                        "architecture_mapper",
                        "code_scout",
                    ]
                    assert all(agent["status"] == "complete" for agent in report["agents"]), report[
                        "agents"
                    ]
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
                    second = exercise_export(connection, report)
                    assert first == second, "Repeated Mermaid export should be deterministic"
                    check_mermaid(first, report["module_map"])
                    assert "shop.amp&amp;label" in first

                    saved = traces / "comparisons"
                    assert json.loads(
                        (saved / f'{report["id"]}.json').read_text(encoding="utf-8")
                    ) == report
                    assert (saved / f'{report["id"]}.md').is_file()

                    cli_report, cli_graph = exercise_cli(project, root)
                    assert cli_report["module_map"] == report["module_map"]
                    assert cli_graph == first, "CLI and HTTP exports should match"
                finally:
                    connection.close()
            finally:
                server.shutdown()
                thread.join(timeout=5)
                assert not thread.is_alive(), "HTTP server did not stop"

        render_with_mermaid({"http": first, "cli": cli_graph}, report["module_map"], root)

    print("Mermaid 导出烟测通过：HTTP 与 CLI 比较、报告保存及 Mermaid 12.4.1 SVG 渲染。")
    print("console.error、pageerror 和 HTTP 5xx 均为 0。")


if __name__ == "__main__":
    main()
