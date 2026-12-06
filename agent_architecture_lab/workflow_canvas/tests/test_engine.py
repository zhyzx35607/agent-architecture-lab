import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_architecture_lab.workflow_canvas import (
    dump_workflow,
    load_workflow,
    run_workflow,
    topological_order,
    validate_workflow,
)
from agent_architecture_lab.workflow_canvas.engine import ApprovalRequired


ROOT = Path(__file__).resolve().parents[1]


class WorkflowCanvasTests(unittest.TestCase):
    def setUp(self):
        self.workflow = load_workflow(ROOT / "example.yaml")

    def test_yaml_round_trip_preserves_canvas_layout_and_graph_order(self):
        restored = load_workflow(dump_workflow(self.workflow))
        self.assertEqual(restored, self.workflow)
        self.assertEqual(topological_order(restored), [
            "prepare_ticket", "classify_ticket", "route_ticket", "review_triage", "triage_result",
        ])

    def test_graph_validation_reports_cycles(self):
        cyclic = {
            "name": "Cycle",
            "nodes": [{"id": "first", "type": "prompt", "template": "one"},
                      {"id": "second", "type": "output", "template": "two"}],
            "edges": [{"from": "first", "to": "second"}, {"from": "second", "to": "first"}],
        }
        with self.assertRaisesRegex(ValueError, "cycle involving: first, second"):
            validate_workflow(cyclic)

    def test_offline_sample_runs_every_configured_component(self):
        events = []
        outputs = run_workflow(
            self.workflow,
            {"ticket": "Urgent: our billing dashboard is down after a duplicate charge."},
            events.append,
        )
        self.assertEqual(set(outputs), {node["id"] for node in self.workflow["nodes"]})
        self.assertEqual([event["step"] for event in events if event["status"] == "complete"],
                         topological_order(self.workflow))
        self.assertTrue(all(event["duration_ms"] >= 0 for event in events if event["status"] == "complete"))
        self.assertIn("Support triage", outputs["triage_result"])
        self.assertIn('"route": "urgent"', outputs["triage_result"])
        self.assertTrue(outputs["review_triage"]["approved"])

    def test_file_write_stays_inside_the_workspace(self):
        workflow = {
            "name": "Confined file output",
            "nodes": [{"id": "write", "type": "file_write", "path": "../outside.txt", "template": "draft"}],
            "edges": [],
        }
        with self.assertRaisesRegex(ValueError, "inside the workflow workspace"):
            run_workflow(workflow, workspace_root=ROOT)


if __name__ == "__main__":
    unittest.main()
