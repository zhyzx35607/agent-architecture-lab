"""Exercise the comparison HTTP entry point and Mermaid graph export."""

import json
from http.client import HTTPConnection
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from replay_viewer import make_server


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

    nodes = module_map["nodes"]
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
        (package / 'quoted"label.py').write_text("VALUE = 1\n", encoding="utf-8")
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
                        'shop.quoted"label',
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
                    assert "shop.quoted&quot;label" in first
                finally:
                    connection.close()
            finally:
                server.shutdown()
                thread.join(timeout=5)
                assert not thread.is_alive(), "HTTP server did not stop"

    print("Mermaid 导出烟测通过：真实比较 HTTP 入口、模块节点、导入边与 Mermaid 结构。")


if __name__ == "__main__":
    main()
