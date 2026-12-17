"""Exercise the Workflow Canvas Mermaid graph CLI against real YAML inputs."""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "agent_architecture_lab" / "workflow_canvas" / "example.yaml"


def run_graph(source, *arguments):
    environment = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-m",
            "agent_architecture_lab.workflow_canvas",
            "graph",
            str(source),
            *map(str, arguments),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )


def check_example_graph(graph):
    nodes = [
        ("prepare_ticket", "Prepare ticket context"),
        ("classify_ticket", "Classify request"),
        ("route_ticket", "Choose queue"),
        ("review_triage", "Review triage"),
        ("triage_result", "Triage summary"),
    ]
    expected_edges = [
        ("prepare_ticket", "classify_ticket"),
        ("classify_ticket", "route_ticket"),
        ("route_ticket", "review_triage"),
        ("review_triage", "triage_result"),
    ]
    assert graph.startswith("flowchart "), graph
    node_lines = [
        match.groups()
        for line in graph.splitlines()
        if (match := re.fullmatch(r'\s*(\w+)\["([^"\n]*)"\]\s*', line))
    ]
    rendered_ids = {}
    for identifier, label in nodes:
        matches = [
            node_id
            for node_id, node_label in node_lines
            if label in node_label and identifier in node_label
        ]
        assert len(matches) == 1, (identifier, label, node_lines)
        rendered_ids[identifier] = matches[0]
    for source, target in expected_edges:
        assert any(
            "-->" in line and re.search(rf"\b{re.escape(rendered_ids[source])}\b", line)
            and re.search(rf"\b{re.escape(rendered_ids[target])}\b", line)
            for line in graph.splitlines()
        ), (source, target, graph)


def check_failure(source, expected_message):
    completed = run_graph(source)
    assert completed.returncode != 0, completed.stdout
    error = completed.stderr.strip()
    assert error, f"Expected a readable error for {source}"
    assert expected_message.casefold() in error.casefold(), error


def main():
    with tempfile.TemporaryDirectory(prefix="architecture-graph-smoke-") as temporary:
        temporary_root = Path(temporary)
        output = temporary_root / "exports" / "workflow.mmd"
        stdout_export = run_graph(EXAMPLE)
        assert stdout_export.returncode == 0, stdout_export.stderr or stdout_export.stdout
        check_example_graph(stdout_export.stdout)

        file_export = run_graph(EXAMPLE, "--mermaid-output", output)
        assert file_export.returncode == 0, file_export.stderr or file_export.stdout
        assert file_export.stdout == ""
        assert output.is_file(), f"Mermaid output was not created: {output}"
        file_graph = output.read_text(encoding="utf-8")
        check_example_graph(file_graph)
        assert file_graph == stdout_export.stdout

        empty_yaml = temporary_root / "empty.yaml"
        empty_yaml.write_text("name: Empty workflow\nnodes: []\nedges: []\n", encoding="utf-8")
        check_failure(empty_yaml, "空流程无法生成流程图")

        unsupported_node_yaml = temporary_root / "unsupported-node.yaml"
        unsupported_node_yaml.write_text(
            "name: Unsupported node\n"
            "nodes:\n"
            "  - id: legacy_step\n"
            "    type: unknown\n"
            "edges: []\n",
            encoding="utf-8",
        )
        check_failure(unsupported_node_yaml, "节点 legacy_step 的类型不受支持，无法生成流程图")

        missing_edge_yaml = temporary_root / "missing-edge.yaml"
        missing_edge_yaml.write_text(
            "name: Missing edge target\n"
            "nodes:\n"
            "  - id: result\n"
            "    type: output\n"
            "    template: Done\n"
            "edges:\n"
            "  - from: absent_node\n"
            "    to: result\n"
            "    input: value\n",
            encoding="utf-8",
        )
        check_failure(missing_edge_yaml, "连线引用了不存在的起始节点：absent_node")

    print("架构流程图 CLI 冒烟检查通过：Mermaid 导出及空流程、缺失节点提示均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
