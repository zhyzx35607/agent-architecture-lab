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

    def test_condition_comparisons_and_branch_selection(self):
        workflow = {
            "name": "金额分流",
            "nodes": [
                {"id": "application", "type": "tool", "tool": "prepare_application"},
                {"id": "condition", "type": "condition", "field": "application.amount",
                 "operator": "greater_than", "value": 1000},
                {"id": "high", "type": "output", "template": "人工确认"},
                {"id": "standard", "type": "output", "template": "自动回执"},
            ],
            "edges": [
                {"from": "application", "to": "condition"},
                {"from": "condition", "to": "high", "when": "true"},
                {"from": "condition", "to": "standard", "when": "false"},
            ],
        }
        events = []
        outputs = run_workflow(workflow, {"amount": 1250}, events.append)
        self.assertEqual(outputs["condition"]["actual"], 1250)
        self.assertEqual(outputs["condition"]["branch"], "true")
        self.assertEqual(outputs["high"], "人工确认")
        self.assertIsNone(outputs["standard"])
        comparison = next(event["comparison"] for event in events if event.get("comparison"))
        self.assertEqual(comparison, {
            "field": "application.amount", "actual": 1250, "operator": "greater_than",
            "expected": 1000, "matched": True, "branch": "true",
        })

        for operator, amount, expected in (
            ("greater_than_or_equal", 1000, 1000), ("less_than", 800, 1000),
            ("less_than_or_equal", 1000, 1000),
        ):
            workflow["nodes"][1].update(operator=operator, value=expected)
            result = run_workflow(workflow, {"amount": amount})
            self.assertTrue(result["condition"]["matched"], operator)

        workflow["nodes"][1].update(field="application.purpose", operator="contains", value="采购")
        self.assertTrue(run_workflow(workflow, {"amount": 1, "purpose": "办公采购申请"})
                        ["condition"]["matched"])
        workflow["nodes"][1].update(operator="equals", value="办公采购申请")
        self.assertTrue(run_workflow(workflow, {"amount": 1, "purpose": "办公采购申请"})
                        ["condition"]["matched"])

    def test_offline_application_example_pauses_or_writes_only_selected_receipt(self):
        workflow = load_workflow(ROOT / "conditional_branches_example.yaml")
        with TemporaryDirectory() as directory:
            low_events = []
            low_outputs = run_workflow(
                workflow, {"applicant": "李明", "amount": 800, "purpose": "办公用品"},
                low_events.append, workspace_root=directory, pause_on_approval=True,
            )
            self.assertTrue((Path(directory) / "receipts/standard-receipt.txt").is_file())
            self.assertFalse((Path(directory) / "receipts/high-amount-receipt.txt").exists())
            self.assertEqual(low_outputs["amount_condition"]["branch"], "false")
            self.assertTrue(any(event["step"] == "review_application" and event["status"] == "skipped"
                                for event in low_events))

            high_events = []
            with self.assertRaises(ApprovalRequired) as pending:
                run_workflow(
                    workflow, {"applicant": "王芳", "amount": 2400, "purpose": "设备采购"},
                    high_events.append, workspace_root=directory, pause_on_approval=True,
                )
            self.assertEqual(pending.exception.fields["application"]["amount"], 2400)
            self.assertEqual(pending.exception.outputs["amount_condition"]["branch"], "true")
            self.assertFalse((Path(directory) / "receipts/high-amount-receipt.txt").exists())
            self.assertTrue(any(event.get("comparison", {}).get("actual") == 2400
                                and event.get("branch") == "true" for event in high_events))


if __name__ == "__main__":
    unittest.main()
