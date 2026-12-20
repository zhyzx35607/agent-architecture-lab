import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_architecture_lab.workflow_canvas.graph import export_mermaid

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = "agent_architecture_lab.workflow_canvas"


class WorkflowGraphExportTests(unittest.TestCase):
    def test_export_preserves_nodes_edges_and_escapes_labels(self):
        workflow = {
            "name": "A workflow",
            "nodes": [
                {"id": "start", "type": "output", "label": 'A "quoted" <label>', "template": "done"},
                {"id": "finish", "type": "output", "template": "finished"},
            ],
            "edges": [{"from": "start", "to": "finish", "when": "result|text"}],
        }

        self.assertEqual(
            export_mermaid(workflow),
            'flowchart TD\n'
            '    node_0["A &quot;quoted&quot; &lt;label&gt;<br/>start (output)"]\n'
            '    node_1["finish<br/>finish (output)"]\n'
            '    node_0 -->|"result#124;text"| node_1\n',
        )

    def test_quotes_edge_labels_with_mermaid_special_characters(self):
        label = '中文 "引号"|管道\\路径 & <tag> [方括号] (括号)\n下一行'
        escaped = '中文 &quot;引号&quot;#124;管道\\路径 &amp; &lt;tag&gt; [方括号] (括号) 下一行'
        for edge, expected in (
            ({"when": label}, escaped),
            ({"when": label, "input": "result"}, escaped + " · result"),
            ({"input": "result"}, "result"),
        ):
            with self.subTest(edge=edge):
                workflow = {
                    "name": "特殊字符边标签",
                    "nodes": [
                        {"id": "start", "type": "output", "template": "start"},
                        {"id": "finish", "type": "output", "template": "done"},
                    ],
                    "edges": [{"from": "start", "to": "finish", **edge}],
                }

                self.assertIn(f'    node_0 -->|"{expected}"| node_1\n', export_mermaid(workflow))

    def test_preserves_literal_entities_in_node_and_edge_labels(self):
        for label, escaped in (
            (
                "#124; #quot; #35; #amp; #60; #9829;",
                "#35;124; #35;quot; #35;35; #35;amp; #35;60; #35;9829;",
            ),
            (
                "&#124; &#35; &#x7c; &quot; &amp; &lt; &gt; &hearts;",
                "&amp;#35;124; &amp;#35;35; &amp;#35;x7c; &amp;quot; &amp;amp; &amp;lt; &amp;gt; &amp;hearts;",
            ),
            (
                "literal <br/> <script>alert(1)</script> <b>bold</b>",
                "literal &lt;br/&gt; &lt;script&gt;alert(1)&lt;/script&gt; &lt;b&gt;bold&lt;/b&gt;",
            ),
        ):
            with self.subTest(label=label):
                workflow = {
                    "name": "Literal entity labels",
                    "nodes": [
                        {"id": "start", "type": "output", "label": label, "template": "start"},
                        {"id": "finish", "type": "output", "template": "done"},
                    ],
                    "edges": [{"from": "start", "to": "finish", "when": label}],
                }

                self.assertEqual(
                    export_mermaid(workflow),
                    "flowchart TD\n"
                    f'    node_0["{escaped}<br/>start (output)"]\n'
                    '    node_1["finish<br/>finish (output)"]\n'
                    f'    node_0 -->|"{escaped}"| node_1\n',
                )

    def test_cli_writes_graph_to_stdout_by_default(self):
        result = subprocess.run(
            [sys.executable, "-m", PACKAGE, "graph", str(ROOT / "agent_architecture_lab/workflow_canvas/example.yaml")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("flowchart TD\n"))
        self.assertEqual(result.stderr, "")

    def test_cli_writes_file_and_creates_parent_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "nested" / "graph.mmd"
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    PACKAGE,
                    "graph",
                    str(ROOT / "agent_architecture_lab/workflow_canvas/example.yaml"),
                    "--mermaid-output",
                    str(output),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertTrue(output.read_text(encoding="utf-8").startswith("flowchart TD\n"))

    def test_cli_reports_invalid_workflows_with_exit_code_two(self):
        with tempfile.TemporaryDirectory() as directory:
            empty_nodes = Path(directory) / "empty.yaml"
            empty_nodes.write_text("name: Empty\nnodes: []\nedges: []\n", encoding="utf-8")
            unsupported_node = Path(directory) / "unsupported-node.yaml"
            unsupported_node.write_text(
                "name: Unsupported node\nnodes:\n  - id: hidden\n    type: unknown\nedges: []\n",
                encoding="utf-8",
            )
            missing_endpoint = Path(directory) / "missing-endpoint.yaml"
            missing_endpoint.write_text(
                "name: Missing endpoint\n"
                "nodes:\n  - id: only\n    type: output\n    template: done\n"
                "edges:\n  - from: only\n    to: absent\n",
                encoding="utf-8",
            )

            for source, expected_message in (
                (empty_nodes, "空流程无法生成流程图，请至少添加一个节点。"),
                (unsupported_node, "节点 hidden 的类型不受支持，无法生成流程图。"),
                (missing_endpoint, "连线引用了不存在的目标节点：absent"),
            ):
                with self.subTest(source=source.name):
                    result = subprocess.run(
                        [sys.executable, "-m", PACKAGE, "graph", str(source)],
                        cwd=ROOT,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(expected_message, result.stderr)
                    self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
