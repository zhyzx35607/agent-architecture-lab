from copy import deepcopy
from pathlib import Path, PureWindowsPath
import unittest

from agent_architecture_lab.workflow_canvas.graph import export_markdown, export_mermaid


class WorkflowMarkdownExportTests(unittest.TestCase):
    def workflow(self):
        return {
            "name": "客服处理流程",
            "nodes": [
                {"id": "start", "type": "output", "label": "开始处理", "template": "start"},
                {"id": "finish", "type": "output", "template": "done"},
            ],
            "edges": [{"from": "start", "to": "finish", "when": "成功", "input": "result"}],
        }

    def test_documents_the_definition_and_embeds_the_existing_mermaid(self):
        workflow = self.workflow()
        original = deepcopy(workflow)

        markdown = export_markdown(workflow, source=Path("examples/客服.yaml"))

        self.assertTrue(markdown.startswith("# 流程定义：客服处理流程\n"))
        self.assertIn("源示例：examples/客服.yaml", markdown)
        self.assertIn("静态定义，不是运行轨迹", markdown)
        self.assertIn("```mermaid\n" + export_mermaid(workflow) + "```\n", markdown)
        self.assertIn("| start | output | 开始处理 |", markdown)
        self.assertIn("| finish | output |  |", markdown)
        self.assertIn("| start | finish | 成功 | result |", markdown)
        self.assertTrue(markdown.endswith("\n"))
        self.assertEqual(workflow, original)

    def test_source_paths_use_forward_slashes_on_every_platform(self):
        for source in (PureWindowsPath("examples", "客服.yaml"), r"examples\客服.yaml"):
            with self.subTest(source=source):
                markdown = export_markdown(self.workflow(), source=source)

                self.assertIn("源示例：examples/客服.yaml", markdown)

    def test_optional_fields_are_not_invented(self):
        workflow = self.workflow()
        workflow["edges"] = [{"from": "start", "to": "finish"}]

        markdown = export_markdown(workflow)

        self.assertNotIn("源示例：", markdown)
        self.assertIn("| start | finish |  |  |", markdown)
        self.assertNotIn("角色", markdown)

    def test_escapes_markdown_tables_headings_links_and_html(self):
        workflow = self.workflow()
        workflow["name"] = "中文 *标题*\n# 注入 <script> & 标题"
        workflow["nodes"][0]["label"] = '中文 | [链接](url) `代码` \\ **粗体** <img> "引号"\n下一行'
        workflow["edges"][0]["when"] = "判断|条件\n```\n## 内容"

        markdown = export_markdown(workflow, source="示例_[文件].yaml\n```\n<注入>")

        self.assertIn("# 流程定义：中文 \\*标题\\*<br/>\\# 注入 &lt;script&gt; &amp; 标题", markdown)
        self.assertIn("源示例：示例\\_\\[文件\\].yaml<br/>\\`\\`\\`<br/>&lt;注入&gt;", markdown)
        self.assertIn(
            '| start | output | 中文 &#124; \\[链接\\]\\(url\\) \\`代码\\` '
            '\\\\ \\*\\*粗体\\*\\* &lt;img&gt; "引号"<br/>下一行 |',
            markdown,
        )
        self.assertIn("| start | finish | 判断&#124;条件<br/>\\`\\`\\`<br/>\\#\\# 内容 | result |", markdown)
        self.assertEqual(markdown.count("\n```mermaid\n"), 1)
        self.assertEqual(markdown.count("\n```\n"), 1)
        self.assertIn("```mermaid\n" + export_mermaid(workflow) + "```\n", markdown)

    def test_preserves_node_and_edge_definition_order(self):
        workflow = self.workflow()
        workflow["nodes"].insert(0, {"id": "extra", "type": "output", "template": "other"})
        workflow["edges"].insert(0, {"from": "extra", "to": "finish", "input": "other"})

        markdown = export_markdown(workflow)

        self.assertLess(markdown.index("| extra | output |"), markdown.index("| start | output |"))
        self.assertLess(markdown.index("| extra | finish |"), markdown.index("| start | finish |"))

    def test_handles_a_workflow_without_edges(self):
        workflow = self.workflow()
        del workflow["edges"]

        markdown = export_markdown(workflow)

        self.assertIn("暂无定义连线。", markdown)
        self.assertNotIn("-->", markdown)

    def test_explains_collapsed_iteration_without_inventing_subflow_edges(self):
        workflow = {
            "name": "迭代示例",
            "nodes": [{
                "id": "each",
                "type": "list_iteration",
                "items": "items",
                "item_variable": "item",
                "subflow": {"nodes": [{"id": "child", "type": "output", "template": "done"}]},
            }],
        }

        markdown = export_markdown(workflow)

        self.assertIn("列表循环仅展示父节点，不展开子流程。", markdown)
        self.assertIn("| each | list\\_iteration |  |", markdown)
        self.assertNotIn("child", markdown)

    def test_validation_errors_are_reused(self):
        for invalid in (
            {"name": "空流程", "nodes": []},
            {"name": "非法节点", "nodes": [{"id": "unknown", "type": "unknown"}]},
            {
                "name": "不存在的连线终点",
                "nodes": [{"id": "start", "type": "output", "template": "done"}],
                "edges": [{"from": "start", "to": "missing"}],
            },
        ):
            with self.subTest(workflow=invalid["name"]):
                with self.assertRaises(ValueError) as mermaid_error:
                    export_mermaid(invalid)
                with self.assertRaisesRegex(ValueError, str(mermaid_error.exception)):
                    export_markdown(invalid)


if __name__ == "__main__":
    unittest.main()
