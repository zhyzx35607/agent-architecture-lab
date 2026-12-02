"""Behavioral checks for workflow contracts and deterministic graph plans."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from workflow_compiler import CompilationError, compile_workflow, parse_workflow


ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "src"
FIXTURE = ROOT / "src" / "workflow_compiler" / "fixtures" / "research.json"
sys.path.insert(0, str(PACKAGE))


class WorkflowCompilerTests(unittest.TestCase):
    def compile_data(self, data):
        return compile_workflow(parse_workflow(data))

    def test_valid_graph_orders_dependencies_and_cli_is_byte_stable(self):
        fixture = FIXTURE.read_text(encoding="utf-8")
        command = [sys.executable, "-m", "workflow_compiler.cli", str(FIXTURE)]
        first = subprocess.run(command, cwd=ROOT, env={**__import__("os").environ,
                                                       "PYTHONPATH": str(PACKAGE)},
                               check=True, capture_output=True).stdout
        second = subprocess.run(command, cwd=ROOT, env={**__import__("os").environ,
                                                        "PYTHONPATH": str(PACKAGE)},
                                check=True, capture_output=True).stdout
        self.assertEqual(first, second)
        result = json.loads(first)
        self.assertEqual(result["plan"]["order"], ["collect", "summarize"])
        self.assertEqual(compile_workflow(parse_workflow(json.loads(fixture))), result["plan"])

    def test_cycle_is_reported(self):
        data = {"name": "cycle", "steps": [
            {"id": "a", "inputs": [{"name": "x", "type": "text"}],
             "outputs": [{"name": "y", "type": "text"}], "with": {"x": "b.y"}},
            {"id": "b", "inputs": [{"name": "x", "type": "text"}],
             "outputs": [{"name": "y", "type": "text"}], "with": {"x": "a.y"}},
        ]}
        with self.assertRaises(CompilationError) as raised:
            self.compile_data(data)
        self.assertIn("cycle", {item["code"] for item in raised.exception.diagnostics})

    def test_missing_required_binding_and_unknown_dependency_are_reported(self):
        data = {"name": "missing", "steps": [
            {"id": "consume", "inputs": [{"name": "value", "type": "text"}],
             "outputs": [], "with": {"value": "absent.value"}},
            {"id": "unbound", "inputs": [{"name": "needed", "type": "text"}],
             "outputs": []},
        ]}
        with self.assertRaises(CompilationError) as raised:
            self.compile_data(data)
        self.assertIn("missing_dependency", {item["code"] for item in raised.exception.diagnostics})
        self.assertIn("missing_input", {item["code"] for item in raised.exception.diagnostics})
        self.assertIn("unreachable_step", {item["code"] for item in raised.exception.diagnostics})

    def test_incompatible_types_are_reported(self):
        data = {"name": "types", "steps": [
            {"id": "produce", "outputs": [{"name": "value", "type": "integer"}]},
            {"id": "consume", "inputs": [{"name": "value", "type": "string"}],
             "outputs": [], "with": {"value": "produce.value"}},
        ]}
        with self.assertRaises(CompilationError) as raised:
            self.compile_data(data)
        self.assertIn("incompatible_type", {item["code"] for item in raised.exception.diagnostics})


if __name__ == "__main__":
    unittest.main()
