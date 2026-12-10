import unittest

from agent_architecture_lab.workflow_portability import copy_for_import, export_yaml, inspect, portable
from agent_architecture_lab.workflow_canvas.engine import load_workflow


class WorkflowPortabilityTests(unittest.TestCase):
    def test_preview_keeps_step_order_and_reports_incomplete_configuration(self):
        source = {
            "name": "预览工作流",
            "nodes": [
                {"id": "draft", "type": "prompt", "template": "总结 {{ticket}}"},
                {"id": "result", "type": "output", "label": "最终结果"},
            ],
            "edges": [{"from": "draft", "to": "result", "input": "draft"}],
        }

        preview = inspect(source)

        self.assertEqual([step["id"] for step in preview["steps"]], ["draft", "result"])
        self.assertEqual(preview["steps"][1]["label"], "最终结果")
        self.assertEqual(preview["missing_required"], [
            {"node": "result", "field": "template", "label": "输出模板"},
        ])
        self.assertEqual(preview["errors"], [])
        self.assertNotIn("template", source["nodes"][1])

    def test_preview_treats_missing_greater_than_value_as_configuration_only(self):
        source = {
            "name": "条件预览",
            "nodes": [
                {"id": "check", "type": "condition", "field": "input.amount", "operator": "greater_than"},
                {"id": "yes", "type": "output", "template": "通过"},
                {"id": "no", "type": "output", "template": "未通过"},
            ],
            "edges": [
                {"from": "check", "to": "yes", "when": "true"},
                {"from": "check", "to": "no", "when": "default"},
            ],
        }

        preview = inspect(source)

        self.assertEqual(preview["missing_required"], [
            {"node": "check", "field": "value", "label": "比较值"},
        ])
        self.assertEqual(preview["errors"], [])

    def test_export_round_trip_preserves_node_edge_order_and_configuration(self):
        workflow = {
            "name": "可分享工作流",
            "nodes": [
                {"id": "first", "type": "prompt", "template": "分析 {{request}}", "model": "offline"},
                {"id": "second", "type": "tool", "tool": "classify_ticket", "settings": {"locale": "zh"}},
                {"id": "last", "type": "output", "template": "完成：{{second}}"},
            ],
            "edges": [
                {"from": "first", "to": "second", "input": "text"},
                {"from": "second", "to": "last", "input": "result"},
            ],
        }

        encoded = export_yaml(workflow)
        restored = load_workflow(encoded)

        self.assertEqual(restored, workflow)
        self.assertEqual([node["id"] for node in restored["nodes"]], ["first", "second", "last"])
        self.assertEqual(restored["edges"], workflow["edges"])
        self.assertEqual(restored["nodes"][1]["settings"], {"locale": "zh"})

    def test_import_copy_is_renamed_and_independent(self):
        source = {
            "name": "源工作流",
            "nodes": [{"id": "result", "type": "output", "template": "{{input}}"}],
            "edges": [],
        }

        copied = copy_for_import(source, "另一个项目的副本")
        copied["nodes"][0]["template"] = "已编辑副本"

        self.assertEqual(copied["name"], "另一个项目的副本")
        self.assertEqual(source["name"], "源工作流")
        self.assertEqual(source["nodes"][0]["template"], "{{input}}")
        self.assertEqual(portable(source), source)


if __name__ == "__main__":
    unittest.main()
