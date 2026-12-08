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

    def test_conditional_example_round_trips_and_runs_only_the_selected_route(self):
        workflow = load_workflow(ROOT.parent.parent / "examples" / "conditional_branches" / "order-routing.yaml")
        restored = load_workflow(dump_workflow(workflow))
        self.assertEqual(restored, workflow)

        cases = [
            ({"order": {"id": "ORD-1", "total": 1680}}, "true", "detailed_order", "standard_order"),
            ({"order": {"id": "ORD-2", "total": 720}}, "default", "standard_order", "detailed_order"),
            ({"order": {"id": "ORD-3"}}, "default", "standard_order", "detailed_order"),
        ]
        for inputs, branch, selected, skipped in cases:
            events = []
            outputs = run_workflow(restored, inputs, events.append)
            comparison = next(event for event in events
                              if event["step"] == "amount_condition" and event["status"] == "complete")
            by_step = {event["step"]: event for event in events if event["status"] != "running"}

            self.assertEqual(comparison["comparison"]["branch"], branch)
            self.assertEqual(by_step[selected]["status"], "complete")
            self.assertEqual(by_step[skipped]["status"], "skipped")
            self.assertEqual(by_step[skipped]["output"], "未被所选分支执行")
            self.assertIn(selected, outputs)
            self.assertNotIn(skipped, outputs)

    def test_condition_operators_support_equality_greater_than_and_text_contains(self):
        cases = [
            ("equals", "status", "paid", {"status": "paid"}),
            ("greater_than", "order.total", 1000, {"order": {"total": 1001}}),
            ("contains", "request", "退款", {"request": "请处理这笔退款"}),
        ]
        for operator, field, value, inputs in cases:
            workflow = {
                "name": "条件运算符检查",
                "nodes": [
                    {"id": "condition", "type": "condition", "field": field,
                     "operator": operator, "value": value},
                    {"id": "matched", "type": "output", "template": "命中"},
                    {"id": "fallback", "type": "output", "template": "默认"},
                ],
                "edges": [
                    {"from": "condition", "to": "matched", "input": "route", "when": "true"},
                    {"from": "condition", "to": "fallback", "input": "route", "when": "default"},
                ],
            }
            events = []
            outputs = run_workflow(workflow, inputs, events.append)
            result = next(event for event in events
                          if event["step"] == "condition" and event["status"] == "complete")
            self.assertTrue(result["comparison"]["matched"])
            self.assertEqual(result["selected_route"], "true")
            self.assertEqual(outputs["matched"], "命中")
            self.assertNotIn("fallback", outputs)

    def test_condition_can_compare_a_field_from_an_upstream_tool_output(self):
        workflow = {
            "name": "上游金额判断",
            "nodes": [
                {"id": "prepare", "type": "tool", "tool": "prepare_application"},
                {"id": "condition", "type": "condition", "field": "prepare.amount",
                 "operator": "greater_than", "value": 1000},
                {"id": "detailed", "type": "output", "template": "详情：{{prepare.amount}}"},
                {"id": "standard", "type": "output", "template": "常规"},
            ],
            "edges": [
                {"from": "prepare", "to": "condition", "input": "application"},
                {"from": "condition", "to": "detailed", "input": "route", "when": "true"},
                {"from": "condition", "to": "standard", "input": "route", "when": "default"},
            ],
        }
        events = []
        outputs = run_workflow(workflow, {"application": {"amount": 1400}}, events.append)
        comparison = next(event["comparison"] for event in events
                         if event["step"] == "condition" and event["status"] == "complete")
        self.assertEqual(comparison["actual"], 1400)
        self.assertEqual(comparison["branch"], "true")
        self.assertEqual(outputs["detailed"], "详情：1400")
        self.assertNotIn("standard", outputs)

    def test_legacy_false_exit_still_runs_its_existing_application_route(self):
        workflow = load_workflow(ROOT / "conditional_branches_example.yaml")
        events = []
        with TemporaryDirectory() as directory:
            outputs = run_workflow(
                workflow,
                {"application": {"amount": 700, "applicant": "申请人甲", "purpose": "办公用品"}},
                events.append,
                workspace_root=directory,
                pause_on_approval=True,
            )
            receipt = Path(directory) / "receipts" / "standard-receipt.txt"
            unused_receipt = Path(directory) / "receipts" / "high-amount-receipt.txt"
            self.assertTrue(receipt.is_file())
            self.assertFalse(unused_receipt.exists())
        result = {event["step"]: event for event in events if event["status"] != "running"}
        self.assertEqual(result["amount_condition"]["selected_route"], "default")
        self.assertEqual(result["standard_receipt"]["status"], "complete")
        self.assertEqual(result["review_application"]["status"], "skipped")
        self.assertNotIn("review_application", outputs)


if __name__ == "__main__":
    unittest.main()
