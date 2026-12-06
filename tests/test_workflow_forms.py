import tempfile
from pathlib import Path
from unittest import TestCase

from agent_architecture_lab.workflow_forms import WorkflowFormStore, map_inputs


class WorkflowFormTests(TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name)
        self.workflow = {
            "parameters": {
                "title": {"type": "string", "required": True},
                "count": {"type": "number", "required": True},
                "method": {"type": "string", "required": True},
            },
            "steps": [],
        }
        self.fields = [
            {"input": "title", "type": "text", "label": "整理标题", "description": "结果名称",
             "default": "周报"},
            {"input": "count", "type": "number", "label": "版本", "description": "数字版本",
             "default": 0},
            {"input": "method", "type": "select", "label": "方式", "description": "选择方式",
             "options": ["要点整理", "段落整理"], "default": "要点整理"},
        ]

    def test_form_maps_values_defaults_and_survives_store_restart(self):
        store = WorkflowFormStore(self.project)
        self.assertEqual(store.get("brief"), {"fields": []})
        saved = store.save("brief", self.workflow, ["title", "count", "method"], self.fields)
        self.assertEqual(saved["fields"], self.fields)
        self.assertEqual(WorkflowFormStore(self.project).get("brief"), saved)
        self.assertEqual(map_inputs(self.workflow, ["title", "count", "method"], saved["fields"],
                                    {"count": 0, "method": "段落整理"}),
                         {"title": "周报", "count": 0, "method": "段落整理"})

    def test_mapping_rejects_missing_unknown_and_wrongly_typed_values(self):
        names = ["title", "count", "method"]
        for fields in (self.fields[:-1], [self.fields[0], self.fields[1], self.fields[0]]):
            with self.assertRaisesRegex(ValueError, "表单字段"):
                map_inputs(self.workflow, names, fields, {})
        with self.assertRaisesRegex(ValueError, "请填写“整理标题”"):
            map_inputs(self.workflow, names, self.fields, {"title": "", "count": 1, "method": "要点整理"})
        with self.assertRaisesRegex(ValueError, "有效数字"):
            map_inputs(self.workflow, names, self.fields, {"title": "周报", "count": True,
                                                            "method": "要点整理"})
        with self.assertRaisesRegex(ValueError, "列表中的选项"):
            map_inputs(self.workflow, names, self.fields, {"title": "周报", "count": 1,
                                                            "method": "内部名称"})

    def test_boolean_parameters_use_single_select_and_empty_fields_clear_form(self):
        workflow = {"parameters": {"include_details": {
            "type": "boolean", "required": True, "default": False,
        }}}
        fields = [{"input": "include_details", "type": "select", "label": "包含详情",
                   "description": "选择是否包含详细内容。", "options": ["true", "false"],
                   "default": False}]
        store = WorkflowFormStore(self.project)
        self.assertEqual(store.save("brief", workflow, ["include_details"], fields)["fields"], fields)
        self.assertEqual(map_inputs(workflow, ["include_details"], fields, {}),
                         {"include_details": False})
        self.assertEqual(map_inputs(workflow, ["include_details"], fields,
                                    {"include_details": "true"}), {"include_details": True})
        self.assertEqual(store.save("brief", workflow, ["include_details"], []),
                         {"fields": []})

    def test_integer_defaults_must_be_integers(self):
        workflow = {"parameters": {"count": {"type": "integer", "required": True}}}
        fields = [{"input": "count", "type": "number", "label": "数量",
                   "default": 1.5}]
        with self.assertRaisesRegex(ValueError, "默认值必须是整数"):
            WorkflowFormStore(self.project).save("brief", workflow, ["count"], fields)

