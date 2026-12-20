import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "agent_architecture_lab.agent_comparison"
WORKFLOW = (
    "name: 中文流程\n"
    "nodes:\n"
    "  - id: begin\n"
    "    type: prompt\n"
    "    label: '开始 \"审核\" <输入> & 条件|一'\n"
    "    template: 不应执行此模型节点\n"
    "    model: forbidden-model\n"
    "  - id: finish\n"
    "    type: output\n"
    "    label: 最终输出\n"
    "    template: '{{input}}'\n"
    "edges:\n"
    "  - from: begin\n"
    "    to: finish\n"
    "    when: '通过|默认'\n"
    "    input: approved\n"
)
MERMAID = (
    "flowchart TD\n"
    '    node_0["开始 &quot;审核&quot; &lt;输入&gt; &amp; 条件#124;一<br/>begin (prompt)"]\n'
    '    node_1["最终输出<br/>finish (output)"]\n'
    '    node_0 -->|"通过#124;默认 · approved"| node_1\n'
)


class WorkflowExportCliTests(unittest.TestCase):
    def run_cli(self, *arguments, import_hook=None):
        environment = os.environ.copy()
        environment.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
        environment["PYTHONPATH"] = os.pathsep.join(
            path for path in (str(ROOT), environment.get("PYTHONPATH", "")) if path
        )
        if import_hook is None:
            command = [sys.executable, "-m", PACKAGE]
        else:
            command = [
                sys.executable, "-c",
                import_hook + "\nimport runpy\nrunpy.run_module(" + repr(PACKAGE)
                + ", run_name='__main__')\n",
            ]
        return subprocess.run(
            command + [str(argument) for argument in arguments],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=45,
            check=False,
        )

    def test_help_distinguishes_workflow_and_module_exports(self):
        completed = self.run_cli("--help")

        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("export-workflow", completed.stdout)
        self.assertIn("export-mermaid", completed.stdout)
        self.assertIn("工作流 YAML", completed.stdout)

        completed = self.run_cli("export-workflow", "--help")

        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("SOURCE", completed.stdout)
        self.assertIn("--mermaid-output PATH", completed.stdout)
        self.assertIn("--markdown-output PATH", completed.stdout)
        self.assertIn("不执行工作流或调用模型", completed.stdout)

    def test_exports_both_formats_from_real_utf8_crlf_yaml(self):
        with TemporaryDirectory(prefix="workflow-cli-") as directory:
            source = Path(directory) / "中文定义.yaml"
            source.write_bytes(WORKFLOW.replace("\n", "\r\n").encode("utf-8"))
            mermaid_output = Path(directory) / "导出结果 [新]" / "流程 & 关系.mmd"
            markdown_output = Path(directory) / "文档 目录" / "流程说明.md"

            completed = self.run_cli(
                "export-workflow", source,
                "--mermaid-output", mermaid_output,
                "--markdown-output", markdown_output,
            )

            self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
            self.assertEqual("", completed.stderr)
            self.assertIn(f"工作流 Mermaid 已导出：{mermaid_output}", completed.stdout)
            self.assertIn(f"工作流 Markdown 已导出：{markdown_output}", completed.stdout)
            self.assertEqual(MERMAID.encode("utf-8"), mermaid_output.read_bytes())
            markdown = markdown_output.read_bytes()
            self.assertIn("中文流程", markdown.decode("utf-8"))
            self.assertIn("中文定义.yaml", markdown.decode("utf-8"))
            self.assertIn(MERMAID, markdown.decode("utf-8"))
            self.assertTrue(markdown.endswith(b"\n"))
            self.assertNotIn(b"\r", markdown)
            self.assertNotIn(b"\r", mermaid_output.read_bytes())

    def test_each_format_can_be_exported_independently(self):
        with TemporaryDirectory(prefix="workflow-cli-") as directory:
            source = Path(directory) / "workflow.yaml"
            source.write_text(WORKFLOW, encoding="utf-8")
            for output_format, suffix in (("mermaid", "mmd"), ("markdown", "md")):
                with self.subTest(output_format=output_format):
                    output = Path(directory) / output_format / f"workflow.{suffix}"

                    completed = self.run_cli(
                        "export-workflow", source, f"--{output_format}-output", output,
                    )

                    self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
                    self.assertEqual("", completed.stderr)
                    self.assertIn(str(output), completed.stdout)
                    self.assertEqual(1, len(completed.stdout.splitlines()))
                    self.assertTrue(output.is_file())

    def test_requires_an_output_path(self):
        completed = self.run_cli("export-workflow", "unused.yaml")

        self.assertEqual(2, completed.returncode)
        self.assertEqual("", completed.stdout)
        self.assertIn("工作流导出失败", completed.stderr)
        self.assertIn("请至少指定 --mermaid-output 或 --markdown-output", completed.stderr)
        self.assertNotIn("Traceback", completed.stderr)

    def test_reports_missing_source_argument_without_traceback(self):
        completed = self.run_cli("export-workflow")

        self.assertEqual(2, completed.returncode)
        self.assertEqual("", completed.stdout)
        self.assertIn("SOURCE", completed.stderr)
        self.assertNotIn("Traceback", completed.stderr)

    def test_reports_missing_invalid_and_malformed_sources(self):
        with TemporaryDirectory(prefix="workflow-cli-") as directory:
            root = Path(directory)
            cases = {
                "missing.yaml": None,
                "malformed.yaml": "name: [未结束\n",
                "empty.yaml": "name: 空流程\nnodes: []\nedges: []\n",
                "invalid.yaml": "name: 无效类型\nnodes:\n  - id: only\n    type: unknown\nedges: []\n",
                "invalid-type.yaml": "name: 无效类型\nnodes:\n  - id: only\n    type: []\nedges: []\n",
                "missing-endpoint.yaml": (
                    "name: 缺少终点\nnodes:\n  - id: only\n"
                    "    type: output\n    template: done\n"
                    "edges:\n  - from: only\n    to: missing\n"
                ),
            }
            for name, text in cases.items():
                with self.subTest(source=name):
                    source = root / name
                    if text is not None:
                        source.write_text(text, encoding="utf-8")
                    output = root / (name + ".mmd")

                    completed = self.run_cli(
                        "export-workflow", source, "--mermaid-output", output,
                    )

                    self.assertEqual(2, completed.returncode, completed.stdout + completed.stderr)
                    self.assertEqual("", completed.stdout)
                    self.assertIn("工作流导出失败", completed.stderr)
                    self.assertNotIn("Traceback", completed.stderr)
                    self.assertFalse(output.exists())

    def test_reports_unwritable_output_path_without_traceback(self):
        with TemporaryDirectory(prefix="workflow-cli-") as directory:
            source = Path(directory) / "workflow.yaml"
            source.write_text(WORKFLOW, encoding="utf-8")
            blocked_parent = Path(directory) / "普通文件"
            blocked_parent.write_text("not a directory", encoding="utf-8")

            completed = self.run_cli(
                "export-workflow", source,
                "--markdown-output", blocked_parent / "workflow.md",
            )

            self.assertEqual(2, completed.returncode)
            self.assertEqual("", completed.stdout)
            self.assertIn("工作流导出失败", completed.stderr)
            self.assertIn("普通文件", completed.stderr)
            self.assertNotIn("Traceback", completed.stderr)

    def test_rejects_shared_output_paths_before_writing(self):
        with TemporaryDirectory(prefix="workflow-cli-") as directory:
            root = Path(directory)
            source = root / "workflow.yaml"
            source.write_text(WORKFLOW, encoding="utf-8")
            output = root / "existing.txt"
            output.write_text("保留已有产物", encoding="utf-8")
            for markdown_output in (output, root / "unused" / ".." / output.name):
                with self.subTest(markdown_output=markdown_output):
                    completed = self.run_cli(
                        "export-workflow", source,
                        "--mermaid-output", output,
                        "--markdown-output", markdown_output,
                    )

                    self.assertEqual(2, completed.returncode)
                    self.assertEqual("", completed.stdout)
                    self.assertIn("互不相同的路径", completed.stderr)
                    self.assertNotIn("Traceback", completed.stderr)
                    self.assertEqual("保留已有产物", output.read_text(encoding="utf-8"))
                    self.assertEqual(WORKFLOW, source.read_text(encoding="utf-8"))
                    self.assertFalse((root / "unused").exists())

    def test_rejects_outputs_overwriting_source_before_writing(self):
        with TemporaryDirectory(prefix="workflow-cli-") as directory:
            root = Path(directory)
            source = root / "workflow.yaml"
            source.write_text(WORKFLOW, encoding="utf-8")
            other_output = root / "new" / "workflow.txt"
            for output_format in ("mermaid", "markdown"):
                for conflicting_path in (source, root / "unused" / ".." / source.name):
                    with self.subTest(output_format=output_format, path=conflicting_path):
                        outputs = {"mermaid": other_output, "markdown": other_output}
                        outputs[output_format] = conflicting_path
                        completed = self.run_cli(
                            "export-workflow", source,
                            "--mermaid-output", outputs["mermaid"],
                            "--markdown-output", outputs["markdown"],
                        )

                        self.assertEqual(2, completed.returncode)
                        self.assertEqual("", completed.stdout)
                        self.assertIn("互不相同的路径", completed.stderr)
                        self.assertNotIn("Traceback", completed.stderr)
                        self.assertEqual(WORKFLOW, source.read_text(encoding="utf-8"))
                        self.assertFalse(other_output.parent.exists())

    def test_rejects_symlink_and_hardlink_path_conflicts(self):
        with TemporaryDirectory(prefix="workflow-cli-") as directory:
            root = Path(directory)
            source = root / "workflow.yaml"
            source.write_text(WORKFLOW, encoding="utf-8")
            output = root / "existing.txt"
            output.write_text("保留已有产物", encoding="utf-8")
            for link_name, create_link in (
                ("symlink", Path.symlink_to), ("hardlink", Path.hardlink_to),
            ):
                for target in (source, output):
                    with self.subTest(link=link_name, target=target.name):
                        alias = root / f"{link_name}-{target.name}"
                        create_link(alias, target)
                        arguments = ["--mermaid-output", alias]
                        if target == output:
                            arguments.extend(("--markdown-output", output))

                        completed = self.run_cli("export-workflow", source, *arguments)

                        self.assertEqual(2, completed.returncode)
                        self.assertEqual("", completed.stdout)
                        self.assertIn("互不相同的路径", completed.stderr)
                        self.assertNotIn("Traceback", completed.stderr)
                        self.assertEqual(WORKFLOW, source.read_text(encoding="utf-8"))
                        self.assertEqual("保留已有产物", output.read_text(encoding="utf-8"))

    def test_missing_optional_dependency_does_not_break_module_export(self):
        import_hook = (
            "import importlib.abc\n"
            "import sys\n"
            "class BlockYaml(importlib.abc.MetaPathFinder):\n"
            "    def find_spec(self, fullname, path=None, target=None):\n"
            "        if fullname == 'yaml' or fullname.startswith('yaml.'):\n"
            "            raise ModuleNotFoundError('blocked YAML dependency', name='yaml')\n"
            "sys.meta_path.insert(0, BlockYaml())\n"
        )
        with TemporaryDirectory(prefix="workflow-cli-") as directory:
            root = Path(directory)
            (root / "main.py").write_text("import helper\n", encoding="utf-8")
            (root / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")

            completed = self.run_cli(
                "export-mermaid", "--workspace", root, import_hook=import_hook,
            )

            self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
            self.assertTrue(completed.stdout.startswith("flowchart TD\n"))
            self.assertIn("main.py", completed.stdout)
            self.assertEqual("", completed.stderr)

            completed = self.run_cli(
                "export-workflow", root / "unused.yaml",
                "--mermaid-output", root / "unused.mmd", import_hook=import_hook,
            )

            self.assertEqual(2, completed.returncode)
            self.assertEqual("", completed.stdout)
            self.assertIn("缺少 PyYAML", completed.stderr)
            self.assertIn("pip install -e '.[workflow]'", completed.stderr)
            self.assertNotIn("Traceback", completed.stderr)

    def test_export_does_not_execute_workflow_or_call_models(self):
        import_hook = (
            "from unittest.mock import patch\n"
            "from agent_architecture_lab.workflow_canvas import engine\n"
            "patch.object(engine, 'run_workflow', side_effect=AssertionError('workflow executed')).start()\n"
            "patch.object(engine.OpenAIClient, '__init__', side_effect=AssertionError('model called')).start()\n"
        )
        with TemporaryDirectory(prefix="workflow-cli-") as directory:
            source = Path(directory) / "workflow.yaml"
            source.write_text(WORKFLOW, encoding="utf-8")
            output = Path(directory) / "workflow.md"

            completed = self.run_cli(
                "export-workflow", source, "--markdown-output", output,
                import_hook=import_hook,
            )

            self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
            self.assertEqual("", completed.stderr)
            self.assertIn(MERMAID, output.read_text(encoding="utf-8"))

if __name__ == "__main__":
    unittest.main()
