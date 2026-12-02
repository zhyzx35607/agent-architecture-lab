"""Behavioral checks for directional tool-contract compatibility."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from agent_architecture_lab.analyzer import SchemaError, analyze_bundle, normalize_schema


def schema(kind="string", **extra):
    return {"type": kind, **extra}


def bundle(planner_args, provider_args, executor_args,
           planner_result=None, provider_result=None, executor_result=None):
    empty = schema("object", properties={}, required=[])
    return {"tools": [{"name": "lookup", "contracts": {
        "planner": {"arguments": planner_args, "result": planner_result or empty},
        "provider": {"arguments": provider_args, "result": provider_result or empty},
        "executor": {"arguments": executor_args, "result": executor_result or empty},
    }}]}


class AnalyzerTests(unittest.TestCase):
    def test_directional_fields_enums_nullability_and_result_paths(self):
        p_args = schema("object", properties={"mode": schema("string", enum=["fast"]),
                                                "query": schema(["string", "null"])},
                        required=["query"])
        v_args = schema("object", properties={"mode": schema("string", enum=["fast", "safe"]),
                                                "query": schema("string")}, required=[])
        e_args = schema("object", properties={"mode": schema("string", enum=["slow"]),
                                                "query": schema("string")}, required=[])
        p_result = schema("object", properties={"ok": schema("boolean")}, required=["ok"])
        v_result = schema("object", properties={"ok": schema("boolean")}, required=[])
        e_result = schema("object", properties={"ok": schema(["boolean", "null"])}, required=[])
        result = analyze_bundle(bundle(p_args, v_args, e_args, p_result, v_result, e_result))
        paths = {(d.edge, d.path, d.classification) for d in result.diagnostics}
        self.assertEqual(result.verdict, "incompatible")
        self.assertIn(("planner->provider:arguments", "$.arguments.required.query", "unsafe_widening"), paths)
        self.assertIn(("planner->provider:arguments", "$.arguments.properties.query", "unsafe_widening"), paths)
        self.assertIn(("provider->executor:arguments", "$.arguments.properties.mode.enum", "unsafe_widening"), paths)
        self.assertIn(("executor->provider:result", "$.result.properties.ok", "unsafe_widening"), paths)

    def test_compatible_narrowing_and_stable_cli_json(self):
        planner_args = schema("object", properties={"q": schema("string")}, required=["q"])
        broad_args = schema("object", properties={"q": schema(["string", "null"])}, required=["q"])
        result = analyze_bundle(bundle(planner_args, broad_args, broad_args))
        self.assertEqual(result.verdict, "compatible")
        self.assertEqual(result.dumps(), result.dumps())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bundle.json"
            path.write_text(json.dumps(bundle(planner_args, broad_args, broad_args)), encoding="utf-8")
            outputs = [subprocess.run([sys.executable, "-m", "agent_architecture_lab.tool_contracts.analyzer_cli",
                                       str(path)], text=True, capture_output=True, check=False)
                       for _ in range(2)]
        self.assertEqual(outputs[0].stdout, outputs[1].stdout)
        self.assertEqual(json.loads(outputs[0].stdout)["verdict"], "compatible")

    def test_unsupported_schema_construct_is_reported(self):
        with self.assertRaisesRegex(SchemaError, "unsupported keyword"):
            normalize_schema({"$ref": "#/defs/query"})


if __name__ == "__main__":
    unittest.main()
