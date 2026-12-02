import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_architecture_lab.tool_contracts.engine import compare, normalize


def snapshot(name="lookup", required=None, enum=None, result_type="string", extra=None):
    properties = {"key": {"type": "string"}}
    if enum is not None:
        properties["key"]["enum"] = enum
    if extra:
        properties.update(extra)
    return {"format": "agent-tool-contract", "version": 1, "tools": [{
        "name": name, "parameters": {"type": "object", "properties": properties,
                                       "required": required or ["key"]},
        "result": {"type": result_type}}]}


class ContractTests(unittest.TestCase):
    def test_classifications_cover_compatibility_axes(self):
        cases = [
            (snapshot(), snapshot(name="search"), "breaking"),
            (snapshot(), snapshot(required=["key", "limit"], extra={"limit": {"type": "integer"}}), "breaking"),
            (snapshot(enum=["a", "b"]), snapshot(enum=["a"]), "breaking"),
            (snapshot(), snapshot(extra={"limit": {"type": "integer"}}), "additive"),
            (snapshot(), snapshot(result_type="object"), "breaking"),
        ]
        for before, after, expected in cases:
            with self.subTest(expected=expected):
                analysis = compare(normalize(before), normalize(after))
                self.assertEqual(analysis.classification, expected)
                self.assertTrue(analysis.changes)

    def test_normalization_and_report_are_deterministic(self):
        data = snapshot(extra={"z": {"type": "string"}, "a": {"type": "boolean"}})
        normalized = normalize(data)
        self.assertEqual(list(normalized.tools[0]["parameters"]["properties"]), ["a", "key", "z"])
        report = compare(normalized, normalize(data)).to_dict()
        self.assertEqual(json.dumps(report, sort_keys=True), json.dumps(report, sort_keys=True))

    def test_cli_exit_codes_and_json(self):
        root = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory() as directory:
            old, new = Path(directory) / "old.json", Path(directory) / "new.json"
            old.write_text(json.dumps(snapshot()), encoding="utf-8")
            new.write_text(json.dumps(snapshot(extra={"limit": {"type": "integer"}})), encoding="utf-8")
            result = subprocess.run([sys.executable, "-m", "agent_architecture_lab.tool_contracts.cli",
                                     str(old), str(new)], cwd=root, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)["classification"], "additive")
            old.write_text(json.dumps(snapshot(enum=["only", "other"])), encoding="utf-8")
            new.write_text(json.dumps(snapshot(enum=["only"])), encoding="utf-8")
            result = subprocess.run([sys.executable, "-m", "agent_architecture_lab.tool_contracts.cli",
                                     str(old), str(new)], cwd=root, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
