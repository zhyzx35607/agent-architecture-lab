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

    def test_presets_persist_values_and_schema_across_store_restart(self):
        fields = [
            {"input": "title", "type": "text", "label": "整理标题", "required": True},
            {"input": "method", "type": "select", "label": "方式", "required": True,
             "options": ["要点整理", "段落整理"]},
        ]
        values = {"title": "周报", "method": "要点整理"}
        store = WorkflowFormStore(self.project)

        saved = store.save_preset("brief", "  常用配置  ", fields, values)
        reloaded = WorkflowFormStore(self.project).list_presets("brief")

        self.assertEqual(len(reloaded), 1)
        self.assertEqual(reloaded[0], saved)
        self.assertEqual(reloaded[0]["name"], "常用配置")
        self.assertEqual(reloaded[0]["values"], values)
        self.assertEqual(reloaded[0]["schema"][0]["name"], "title")
        self.assertEqual(reloaded[0]["schema"][1]["options"], ["要点整理", "段落整理"])

    def test_presets_can_be_renamed_and_deleted(self):
        store = WorkflowFormStore(self.project)
        fields = [{"name": "title", "type": "text", "label": "标题"}]
        first = store.save_preset("brief", "常用", fields, {"title": "周报"})
        store.save_preset("brief", "备用", fields, {"title": "纪要"})

        renamed = store.rename_preset("brief", "常用", "团队常用")

        self.assertEqual(renamed["id"], first["id"])
        self.assertEqual([item["name"] for item in store.list_presets("brief")], ["团队常用", "备用"])
        with self.assertRaisesRegex(ValueError, "已存在"):
            store.rename_preset("brief", "团队常用", "备用")
        self.assertTrue(store.delete_preset("brief", "团队常用"))
        self.assertFalse(store.delete_preset("brief", "团队常用"))
        self.assertEqual([item["name"] for item in store.list_presets("brief")], ["备用"])

    def test_presets_keep_their_schema_snapshot_after_form_changes(self):
        store = WorkflowFormStore(self.project)
        original_fields = [{"input": "method", "type": "select", "label": "方式",
                            "required": True, "options": ["要点整理", "段落整理"]}]
        original = store.save_preset("brief", "初始", original_fields,
                                     {"method": "要点整理"})
        updated_fields = [
            {"input": "method", "type": "select", "label": "新版方式",
             "required": True, "options": ["表格", "段落"]},
            {"input": "audience", "type": "text", "label": "受众"},
        ]
        store.save_preset("brief", "新版", updated_fields,
                          {"method": "表格", "audience": "团队"})

        presets = WorkflowFormStore(self.project).list_presets("brief")

        self.assertEqual(presets[0], original)
        self.assertEqual(presets[0]["schema"][0]["options"], ["要点整理", "段落整理"])
        self.assertEqual([field["name"] for field in presets[1]["schema"]], ["method", "audience"])

    def test_sensitive_preset_values_are_excluded_from_results_and_storage(self):
        store = WorkflowFormStore(self.project)
        fields = [
            {"name": "topic", "type": "text", "label": "主题"},
            {"name": "api_key", "type": "text", "label": "API key"},
            {"name": "accessToken", "type": "text", "label": "访问令牌"},
            {"name": "password", "type": "text", "label": "密码"},
        ]
        secrets = {"api_key": "api-secret-value", "accessToken": "token-secret-value",
                   "password": "password-secret-value"}

        saved = store.save_preset("brief", "普通配置", fields,
                                  {"topic": "周报", **secrets})
        path = self.project / ".agent-lab" / "workflow_forms" / "presets" / "brief.json"
        disk_data = path.read_text(encoding="utf-8")

        self.assertEqual(saved["values"], {"topic": "周报"})
        self.assertEqual(WorkflowFormStore(self.project).list_presets("brief")[0]["values"],
                         {"topic": "周报"})
        for secret in secrets.values():
            self.assertNotIn(secret, disk_data)

    def test_presets_reject_duplicate_names_unknown_fields_and_invalid_values(self):
        store = WorkflowFormStore(self.project)
        fields = [{"name": "method", "type": "select", "label": "方式",
                   "options": ["要点整理", "段落整理"]}]
        store.save_preset("brief", "常用", fields, {"method": "要点整理"})

        with self.assertRaisesRegex(ValueError, "已存在"):
            store.save_preset("brief", "常用", fields, {"method": "段落整理"})
        with self.assertRaises(ValueError):
            store.save_preset("brief", "../逃逸", fields, {"method": "要点整理"})
        with self.assertRaisesRegex(ValueError, "未知字段"):
            store.save_preset("brief", "未知", fields, {"missing": "值"})
        with self.assertRaisesRegex(ValueError, "值无效"):
            store.save_preset("brief", "无效选项", fields, {"method": "内部名称"})
