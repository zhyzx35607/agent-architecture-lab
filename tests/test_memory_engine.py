import json
from pathlib import Path
import subprocess
import sys
import unittest

from src.memory_engine import MemoryRecord, retrieve, preview_consolidation


ROOT = Path(__file__).resolve().parents[1]


class MemoryEngineTests(unittest.TestCase):
    def setUp(self):
        payload = json.loads((ROOT / "fixtures/memory.json").read_text())
        self.records = [MemoryRecord.from_dict(row) for row in payload["records"]]
        self.payload = payload

    def test_budget_and_provenance_are_retained(self):
        selected = retrieve(self.records, "project launch", now=self.payload["now"], token_budget=9)
        self.assertLessEqual(sum(item.token_cost for item in selected), 9)
        proposals = preview_consolidation(self.records)
        merged = next(item for item in proposals if set(item.record_ids) == {"launch-a", "launch-b"})
        self.assertEqual({source.source_id for source in merged.sources}, {"meeting-1", "plan-2"})

    def test_contradiction_is_not_merged_and_evidence_survives(self):
        proposals = preview_consolidation(self.records)
        self.assertFalse(any("launch-c" in item.record_ids for item in proposals))
        self.assertEqual(self.records[2].sources[0].source_id, "email-3")

    def test_cli_output_is_byte_stable(self):
        for operation in ("retrieve", "preview-consolidation"):
            command = [sys.executable, "-m", "src.memory_engine", operation, "fixtures/memory.json"]
            first = subprocess.check_output(command, cwd=ROOT)
            second = subprocess.check_output(command, cwd=ROOT)
            self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
