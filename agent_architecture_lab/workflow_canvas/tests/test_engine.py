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
from agent_architecture_lab.workflow_canvas.engine import ApprovalRequired, HumanEditRequired
from agent_architecture_lab.workflow_retry import prepare_step_retry_checkpoint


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
        for allow_missing_configuration in (False, True):
            with self.subTest(allow_missing_configuration=allow_missing_configuration):
                with self.assertRaisesRegex(ValueError, "cycle involving: first, second"):
                    validate_workflow(cyclic, allow_missing_configuration=allow_missing_configuration)

    def test_strict_validation_rejects_missing_required_configuration(self):
        workflow = {
            "name": "Incomplete",
            "nodes": [{"id": "draft", "type": "prompt"}],
            "edges": [],
        }

        with self.assertRaisesRegex(ValueError, "Node draft needs a template"):
            validate_workflow(workflow)

        self.assertIs(validate_workflow(workflow, allow_missing_configuration=True), workflow)

    def test_details_validation_accepts_missing_configuration_for_all_configurable_types(self):
        kinds = [
            "prompt", "output", "approval", "human_edit", "file_write", "tool",
            "condition", "list_iteration",
        ]
        workflow = {
            "name": "Incomplete canvas",
            "nodes": [{"id": kind, "type": kind} for kind in kinds],
            "edges": [
                {"from": "condition", "to": "prompt", "when": "true"},
                {"from": "condition", "to": "output", "when": "default"},
            ],
        }

        self.assertIs(validate_workflow(workflow, allow_missing_configuration=True), workflow)
        self.assertEqual(workflow["nodes"], [{"id": kind, "type": kind} for kind in kinds])

    def test_details_validation_rejects_invalid_present_fields_when_other_fields_are_missing(self):
        cases = [
            ("prompt", {"template": "   "}, "needs a template"),
            ("approval", {"editable_fields": []}, "editable_fields"),
            ("human_edit", {"instructions": "   "}, "需要填写说明文字"),
            ("file_write", {"path": None}, "needs a non-empty path"),
            ("tool", {"tool": "unknown"}, "needs a supported tool"),
            ("condition", {"operator": "contains", "value": 42}, "必须是文本"),
            ("list_iteration", {"subflow": None}, "需要子流程图"),
        ]
        for kind, configuration, message in cases:
            with self.subTest(kind=kind):
                workflow = {
                    "name": "Invalid configuration",
                    "nodes": [{"id": "pending", "type": kind, **configuration}],
                    "edges": [],
                }
                with self.assertRaisesRegex(ValueError, message):
                    validate_workflow(workflow, allow_missing_configuration=True)

    def test_offline_sample_runs_every_configured_component(self):
        events = []
        ticket = "Urgent: our billing dashboard is down after a duplicate charge."
        outputs = run_workflow(
            self.workflow,
            {"ticket": ticket},
            events.append,
        )
        self.assertEqual(set(outputs), {node["id"] for node in self.workflow["nodes"]})
        self.assertEqual([event["step"] for event in events if event["status"] == "complete"],
                         topological_order(self.workflow))
        self.assertTrue(all(event["duration_ms"] >= 0 for event in events if event["status"] == "complete"))
        for step in topological_order(self.workflow):
            started = next(event for event in events if event["step"] == step and event["status"] == "running")
            completed = next(event for event in events if event["step"] == step and event["status"] == "complete")
            self.assertEqual(started["started_at"], completed["started_at"])
            self.assertIsNone(started["ended_at"])
            self.assertIsNone(started["duration_ms"])
            self.assertLessEqual(started["started_at"], completed["ended_at"])
            self.assertIsInstance(started["inputs"], dict)
            self.assertEqual(started["inputs"], completed["inputs"])
        self.assertEqual(events[0]["inputs"]["ticket"], ticket)
        classify = next(event for event in events
                        if event["step"] == "classify_ticket" and event["status"] == "complete")
        self.assertEqual(classify["inputs"]["text"], outputs["prepare_ticket"])
        self.assertIn("Support triage", outputs["triage_result"])
        self.assertIn('"route": "urgent"', outputs["triage_result"])
        self.assertTrue(outputs["review_triage"]["approved"])

    def test_retry_reuses_completed_predecessors_and_replaces_failed_step_inputs(self):
        workflow = {
            "name": "失败步骤重跑",
            "nodes": [
                {"id": "prepare", "type": "output", "template": "原始：{{ticket}}"},
                {"id": "failed", "type": "output", "template": "{{revision}}"},
                {"id": "finish", "type": "output", "template": "{{prepare}} / {{failed}}"},
            ],
            "edges": [
                {"from": "prepare", "to": "failed", "input": "source"},
                {"from": "failed", "to": "finish", "input": "result"},
            ],
        }
        first_run_events = []
        with self.assertRaisesRegex(ValueError, "references unavailable value"):
            run_workflow(workflow, {"ticket": "账单故障"}, first_run_events.append)
        completed = {
            event["step"]: event["output"]
            for event in first_run_events
            if event["status"] == "complete"
        }
        checkpoint = prepare_step_retry_checkpoint(
            workflow,
            completed,
            "failed",
            {"revision": "已修正"},
        )

        retry_events = []
        outputs = run_workflow(
            workflow,
            {"ticket": "账单故障"},
            retry_events.append,
            checkpoint=checkpoint,
        )

        self.assertEqual(checkpoint["outputs"], {"prepare": "原始：账单故障"})
        self.assertEqual([event["step"] for event in retry_events if event["status"] == "complete"],
                         ["failed", "finish"])
        failed_inputs = next(event["inputs"] for event in retry_events
                             if event["step"] == "failed" and event["status"] == "running")
        self.assertEqual(failed_inputs, {"revision": "已修正"})
        self.assertEqual(outputs["prepare"], "原始：账单故障")
        self.assertEqual(outputs["failed"], "已修正")
        self.assertEqual(outputs["finish"], "原始：账单故障 / 已修正")

    def test_file_write_stays_inside_the_workspace(self):
        workflow = {
            "name": "Confined file output",
            "nodes": [{"id": "write", "type": "file_write", "path": "../outside.txt", "template": "draft"}],
            "edges": [],
        }
        with self.assertRaisesRegex(ValueError, "inside the workflow workspace"):
            run_workflow(workflow, workspace_root=ROOT)

    def test_human_edit_resumes_from_checkpoint_without_rerunning_completed_nodes(self):
        workflow = {
            "name": "人工编辑通知",
            "nodes": [
                {"id": "draft", "type": "output", "template": "维护日期：2026年12月12日"},
                {"id": "edit", "type": "human_edit", "instructions": "请确认日期",
                 "editable_fields": ["content"]},
                {"id": "write", "type": "file_write", "path": "notice.txt",
                 "template": "{{edit.content}}"},
            ],
            "edges": [
                {"from": "draft", "to": "edit", "input": "content"},
                {"from": "edit", "to": "write", "input": "content"},
            ],
        }
        with TemporaryDirectory() as directory:
            initial_events = []
            with self.assertRaises(HumanEditRequired) as stopped:
                run_workflow(workflow, on_event=initial_events.append, workspace_root=directory,
                             pause_on_approval=True)

            pending = stopped.exception
            self.assertEqual(pending.fields, {"content": "维护日期：2026年12月12日"})
            self.assertFalse((Path(directory) / "notice.txt").exists())

            edited = {"content": "维护日期：2027年1月15日"}
            resumed_events = []
            outputs = run_workflow(
                workflow,
                on_event=resumed_events.append,
                workspace_root=directory,
                checkpoint={
                    "step": pending.step,
                    "outputs": pending.outputs,
                    "submitted_fields": edited,
                    "original_fields": pending.fields,
                },
                pause_on_approval=True,
            )

            self.assertNotIn("draft", [event["step"] for event in resumed_events])
            self.assertEqual((Path(directory) / "notice.txt").read_text(encoding="utf-8"), edited["content"])
            completed_edit = next(event for event in resumed_events
                                  if event["step"] == "edit" and event["status"] == "complete")
            self.assertEqual(completed_edit["original_output"], pending.fields)
            self.assertEqual(completed_edit["edited_output"], edited)
            self.assertEqual(outputs["edit"], edited)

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

    def test_list_iteration_runs_subflow_in_input_order_and_reports_each_result(self):
        workflow = {
            "name": "逐项回执",
            "nodes": [{
                "id": "receipts",
                "type": "list_iteration",
                "items": "names",
                "item_variable": "name",
                "subflow": {
                    "name": "生成回执",
                    "nodes": [{
                        "id": "receipt",
                        "type": "output",
                        "template": "第 {{iteration_index}} 项：{{name}}",
                    }],
                    "edges": [],
                },
            }],
            "edges": [],
        }
        events = []
        outputs = run_workflow(workflow, {"names": ["林青", "周宁", "陈禾"]}, events.append)

        results = outputs["receipts"]
        self.assertEqual([result["index"] for result in results], [1, 2, 3])
        self.assertEqual([result["input"] for result in results], ["林青", "周宁", "陈禾"])
        self.assertEqual([result["output"] for result in results], [
            "第 1 项：林青", "第 2 项：周宁", "第 3 项：陈禾",
        ])
        completed = [event for event in events if event.get("type") == "list_iteration_item"
                     and event["status"] == "complete"]
        self.assertEqual([event["iteration"] for event in completed], [1, 2, 3])
        self.assertEqual([event["input"] for event in completed], ["林青", "周宁", "陈禾"])
        progress = [event for event in events if event.get("type") == "list_iteration"
                    and "iterations" in event]
        self.assertEqual(progress[0]["iterations"][0]["status"], "running")
        self.assertEqual([row["status"] for row in progress[1]["iterations"]], ["complete"])
        self.assertEqual(progress[-1]["status"], "complete")
        self.assertEqual([row["index"] for row in progress[-1]["iterations"]], [1, 2, 3])

        empty_events = []
        empty = run_workflow(workflow, {"names": "\n  \n"}, empty_events.append)
        self.assertEqual(empty["receipts"], [])
        self.assertEqual(empty_events[-1]["message"], "无待处理项")

        recoverable = {
            **workflow,
            "nodes": [{
                **workflow["nodes"][0],
                "subflow": {
                    **workflow["nodes"][0]["subflow"],
                    "nodes": [{
                        "id": "receipt",
                        "type": "output",
                        "template": "{{name.receipt}}",
                    }],
                },
            }],
        }
        partial = run_workflow(recoverable, {"names": [{}, {"receipt": "已处理"}]})["receipts"]
        self.assertEqual([result["status"] for result in partial], ["error", "complete"])
        self.assertEqual(partial[0]["input"], {})
        self.assertIn("references unavailable value", partial[0]["error"])
        self.assertEqual(partial[1]["output"], "已处理")

    def test_list_iteration_rejects_nested_loop(self):
        workflow = {
            "name": "嵌套循环",
            "nodes": [{
                "id": "outer",
                "type": "list_iteration",
                "items": "names",
                "item_variable": "name",
                "subflow": {
                    "name": "内层循环",
                    "nodes": [{
                        "id": "inner",
                        "type": "list_iteration",
                        "items": "names",
                        "item_variable": "child",
                        "subflow": {"name": "不可用", "nodes": [], "edges": []},
                    }],
                    "edges": [],
                },
            }],
            "edges": [],
        }
        with self.assertRaisesRegex(ValueError, "不支持嵌套循环"):
            validate_workflow(workflow)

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
