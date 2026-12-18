import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = "agent_architecture_lab.workflow_canvas"


class WorkflowNodeDetailsTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.source = Path(self.temporary_directory.name) / "workflow.yaml"
        self.workflow = {
            "name": "Node details",
            "nodes": [
                {
                    "id": "draft",
                    "type": "prompt",
                    "label": "Write draft",
                    "template": "Draft {{request}}",
                    "operation_note": "Prepare a response",
                    "settings": {"enabled": False, "limit": 0, "tags": ["draft"]},
                    "x": 80,
                    "y": 100,
                    "layout": {"collapsed": True},
                },
                {"id": "review", "type": "prompt"},
                {"id": "final", "type": "output", "label": "Final", "template": "{{review}}"},
            ],
            "edges": [
                {"from": "draft", "to": "review", "input": "draft"},
                {"from": "review", "to": "final"},
            ],
        }
        self._write_workflow()

    def _write_workflow(self):
        self.source.write_text(yaml.safe_dump(self.workflow, sort_keys=False), encoding="utf-8")

    def _run_cli(self, command, *arguments):
        return subprocess.run(
            [sys.executable, "-m", PACKAGE, command, str(self.source), *arguments],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_cli_returns_configured_node_details_and_connections(self):
        result = self._run_cli("node-details", "--node", "draft")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            json.loads(result.stdout),
            {
                "id": "draft",
                "label": "Write draft",
                "type": "prompt",
                "configuration": {
                    "template": "Draft {{request}}",
                    "operation_note": "Prepare a response",
                    "settings": {"enabled": False, "limit": 0, "tags": ["draft"]},
                },
                "missing_configuration": [],
                "inputs": [],
                "outputs": [{"to": "review", "input": "draft", "when": None}],
                "configuration_prompt": None,
            },
        )

    def test_cli_serializes_yaml_date_configuration(self):
        self.workflow["nodes"][0]["review_date"] = date(2026, 12, 18)
        self._write_workflow()

        result = self._run_cli("node-details", "--node", "draft")

        self.assertEqual(result.returncode, 0, result.stderr)
        details = json.loads(result.stdout)
        self.assertEqual(details["configuration"]["review_date"], "2026-12-18")

    def test_cli_reports_missing_configuration_and_connections(self):
        result = self._run_cli("node-details", "--node", "review")

        self.assertEqual(result.returncode, 0, result.stderr)
        details = json.loads(result.stdout)
        self.assertEqual(details["id"], "review")
        self.assertEqual(details["label"], "review")
        self.assertEqual(details["configuration"], {})
        self.assertEqual(details["missing_configuration"], ["template"])
        self.assertEqual(details["inputs"], [{"from": "draft", "input": "draft", "when": None}])
        self.assertEqual(details["outputs"], [{"to": "final", "input": "input", "when": None}])
        self.assertEqual(
            details["configuration_prompt"],
            "节点“review”（prompt）缺少必填配置：template。请补充后再继续。",
        )

    def test_cli_reports_isolated_nodes_with_and_without_missing_configuration(self):
        cases = [
            ("file_write", "  Save file  ", "Save file", ["path", "template"]),
            ("reviewer", "   ", "isolated", []),
        ]
        for kind, label, expected_label, missing in cases:
            with self.subTest(kind=kind):
                self.workflow = {
                    "name": "Isolated node",
                    "nodes": [{"id": "isolated", "type": kind, "label": label}],
                }
                self._write_workflow()

                result = self._run_cli("node-details", "--node", "isolated")

                self.assertEqual(result.returncode, 0, result.stderr)
                details = json.loads(result.stdout)
                self.assertEqual(details["label"], expected_label)
                self.assertEqual(details["configuration"], {})
                self.assertEqual(details["missing_configuration"], missing)
                self.assertEqual(details["inputs"], [])
                self.assertEqual(details["outputs"], [])
                self.assertEqual(
                    details["configuration_prompt"],
                    "节点“Save file”（file_write）缺少必填配置：path、template。请补充后再继续。"
                    if missing else None,
                )

    def test_cli_preserves_connection_order_and_branch_metadata(self):
        self.workflow = {
            "name": "Ordered branches",
            "nodes": [
                {"id": "first", "type": "output", "template": "First"},
                {"id": "second", "type": "output", "template": "Second"},
                {"id": "route", "type": "condition", "field": "ready",
                 "operator": "equals", "value": False},
                {"id": "fallback", "type": "output", "template": "Fallback"},
                {"id": "selected", "type": "output", "template": "Selected"},
            ],
            "edges": [
                {"from": "route", "to": "fallback", "when": "default"},
                {"from": "second", "to": "route", "input": "secondary"},
                {"from": "route", "to": "selected", "input": "selected", "when": "true"},
                {"from": "first", "to": "route", "input": "primary"},
            ],
        }
        self._write_workflow()

        result = self._run_cli("node-details", "--node", "route")

        self.assertEqual(result.returncode, 0, result.stderr)
        details = json.loads(result.stdout)
        self.assertEqual(details["configuration"], {
            "field": "ready", "operator": "equals", "value": False,
        })
        self.assertEqual(details["missing_configuration"], [])
        self.assertIsNone(details["configuration_prompt"])
        self.assertEqual(details["inputs"], [
            {"from": "second", "input": "secondary", "when": None},
            {"from": "first", "input": "primary", "when": None},
        ])
        self.assertEqual(details["outputs"], [
            {"to": "fallback", "input": "input", "when": "default"},
            {"to": "selected", "input": "selected", "when": "true"},
        ])

        fallback_result = self._run_cli("node-details", "--node", "fallback")

        self.assertEqual(fallback_result.returncode, 0, fallback_result.stderr)
        self.assertEqual(json.loads(fallback_result.stdout)["inputs"], [
            {"from": "route", "input": "input", "when": "default"},
        ])

    def test_cli_reports_unknown_node_with_exit_code_two(self):
        result = self._run_cli("node-details", "--node", "missing")

        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(), "工作流中不存在节点：missing")

    def test_details_rejects_present_but_invalid_configuration(self):
        self.workflow["nodes"][1]["template"] = ""
        self._write_workflow()

        result = self._run_cli("node-details", "--node", "review")

        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("Node review needs a template", result.stderr)

    def test_details_keeps_structural_and_edge_validation(self):
        self.workflow["edges"][0]["to"] = "missing"
        self._write_workflow()

        result = self._run_cli("node-details", "--node", "draft")

        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("Edge references missing target node: missing", result.stderr)

    def test_graph_cli_remains_strict_and_mermaid_output_is_unchanged(self):
        incomplete_result = self._run_cli("graph")
        self.assertEqual(incomplete_result.returncode, 2)
        self.assertEqual(incomplete_result.stdout, "")
        self.assertIn("Node review needs a template", incomplete_result.stderr)

        self.workflow["nodes"][1]["template"] = "Review {{draft}}"
        self._write_workflow()
        result = self._run_cli("graph")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            result.stdout,
            'flowchart TD\n'
            '    node_0["Write draft<br/>draft (prompt)"]\n'
            '    node_1["review<br/>review (prompt)"]\n'
            '    node_2["Final<br/>final (output)"]\n'
            '    node_0 -->|draft| node_1\n'
            '    node_1 --> node_2\n',
        )


if __name__ == "__main__":
    unittest.main()
