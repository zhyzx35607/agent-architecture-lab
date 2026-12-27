"""Exercise saved agent-run comparisons through the public CLI entry point."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_architecture_lab.agent_comparison.__main__ import main


TASK = "检查同一任务的最终回答和工具调用变化。"


def tool_call(sequence, name, arguments):
    return {
        "sequence": sequence,
        "kind": "tool_call",
        "label": f"{name} completed",
        "data": {
            "name": name,
            "arguments": arguments,
            "result": {"ok": True},
        },
    }


def agent_result(answer, elapsed_seconds, events):
    return {
        "name": "code_scout",
        "description": "检查仓库中的调用记录",
        "status": "complete",
        "answer": answer,
        "elapsed_seconds": elapsed_seconds,
        "events": events,
        "trace": {"version": 1, "persona": "code_scout", "events": events},
        "artifacts": [],
        "error": None,
    }


def write_run(directory, identifier, agent, *, task=TASK):
    source = directory / f"{identifier}.json"
    source.write_text(
        json.dumps({
            "version": 1,
            "id": identifier,
            "task": task,
            "context": "使用同一份共享上下文。",
            "created_at": "2026-12-20T12:00:00Z",
            "workspace": ".",
            "agents": [agent],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    return source


def invoke_cli(before, after, *, markdown_output=None):
    arguments = ["compare-runs", "--before", str(before), "--after", str(after)]
    if markdown_output is not None:
        arguments.extend(["--markdown-output", str(markdown_output)])
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        try:
            return_code = main(arguments)
        except SystemExit as exc:
            return_code = exc.code
    return return_code, stdout.getvalue(), stderr.getvalue()


class AgentRunComparisonCliTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="agent-run-comparison-cli-")
        self.addCleanup(temporary.cleanup)
        self.runs_directory = Path(temporary.name) / "保存的运行记录"
        self.runs_directory.mkdir()

    def test_cli_shows_final_answers_call_changes_and_signed_elapsed_delta(self):
        before = agent_result("旧版最终结论：需要继续查找入口。", 2.5, [
            tool_call(1, "read_file", {"path": "README.md"}),
            tool_call(2, "search_text", {"pattern": "legacy_entry"}),
        ])
        after = agent_result("新版最终结论：已确认正式入口。", 1.25, [
            tool_call(1, "read_file", {"path": "README.md"}),
            tool_call(2, "list_files", {"pattern": "new_*.py"}),
        ])
        before_path = write_run(self.runs_directory, "before", before)
        after_path = write_run(self.runs_directory, "after", after)
        markdown_output = self.runs_directory / "比较报告.md"
        original_sources = {
            source: source.read_bytes() for source in (before_path, after_path)
        }

        with patch(
            "agent_architecture_lab.agent_comparison.__main__.run_comparison"
        ) as run_agents:
            return_code, stdout, stderr = invoke_cli(
                before_path, after_path, markdown_output=markdown_output
            )

        self.assertEqual(0, return_code, stdout + stderr)
        self.assertEqual("", stderr)
        run_agents.assert_not_called()
        self.assertTrue(markdown_output.is_file())
        markdown = markdown_output.read_text(encoding="utf-8")
        self.assertTrue(markdown.startswith("#"), markdown)
        for report_name, report in (("stdout", stdout), ("markdown", markdown)):
            with self.subTest(report=report_name):
                self.assertIn(TASK, report)
                self.assertIn("最终回答", report)
                self.assertIn(before["answer"], report)
                self.assertIn(after["answer"], report)
                self.assertIn("code_scout", report)
                self.assertIn("read_file", report)
                self.assertIn("search_text", report)
                self.assertIn("list_files", report)
                self.assertRegex(report, r"新增|增加|添加")
                self.assertRegex(report, r"移除|减少|删除")
                self.assertIn("耗时", report)
                self.assertRegex(report, r"\b2\.5(?:0+)?\b")
                self.assertRegex(report, r"\b1\.25(?:0+)?\b")
                self.assertRegex(report, r"[-−]1\.25(?:0+)?\b")
        for source, original in original_sources.items():
            self.assertEqual(original, source.read_bytes())

    def test_cli_preserves_repeated_calls_and_reports_order_additions_and_removals(self):
        before_names = ["search_text", "read_file", "read_file", "list_files", "write_file"]
        after_names = ["read_file", "list_files", "read_file", "search_text", "read_file"]
        before_events = [
            tool_call(sequence, name, {"path": "README.md"})
            for sequence, name in enumerate(before_names, start=1)
        ]
        after_events = [
            tool_call(sequence, name, {"path": "README.md"})
            for sequence, name in enumerate(after_names, start=1)
        ]
        before_path = write_run(
            self.runs_directory, "before", agent_result("旧回答", 1.0, before_events)
        )
        after_path = write_run(
            self.runs_directory, "after", agent_result("新回答", 1.0, after_events)
        )

        return_code, stdout, stderr = invoke_cli(before_path, after_path)

        self.assertEqual(0, return_code, stdout + stderr)
        self.assertEqual("", stderr)
        before_calls = stdout.split("#### 基线工具调用", 1)[1].split("#### 当前工具调用", 1)[0]
        after_calls = stdout.split("#### 当前工具调用", 1)[1].split("- 调用总数", 1)[0]
        self.assertEqual(before_names, re.findall(r"(?m)^\d+\.\s+`([^`]+)`", before_calls))
        self.assertEqual(after_names, re.findall(r"(?m)^\d+\.\s+`([^`]+)`", after_calls))
        self.assertRegex(stdout, r"read_file[^\n]*\b2\b[^\n]*\b3\b[^\n]*\+1\b")
        self.assertRegex(stdout, r"write_file[^\n]*\b1\b[^\n]*\b0\b[^\n]*-1\b")
        self.assertRegex(stdout, r"共有调用的相对顺序：(有变化|变化|不同)(?:\n|$)")

    def test_cli_does_not_confuse_insertions_with_reordering_shared_calls(self):
        before = agent_result("相同回答", 1.0, [
            tool_call(1, "read_file", {}),
            tool_call(2, "search_text", {}),
        ])
        after = agent_result("相同回答", 1.0, [
            tool_call(1, "list_files", {}),
            tool_call(2, "read_file", {}),
            tool_call(3, "search_text", {}),
        ])
        before_path = write_run(self.runs_directory, "before", before)
        after_path = write_run(self.runs_directory, "after", after)

        return_code, stdout, stderr = invoke_cli(before_path, after_path)

        self.assertEqual(0, return_code, stdout + stderr)
        self.assertRegex(stdout, r"list_files[^\n]*\b0\b[^\n]*\b1\b[^\n]*\+1\b")
        self.assertRegex(stdout, r"共有调用的相对顺序：(相同|未变化|不变)(?:\n|$)")

    def test_cli_reports_identical_answers_tools_and_elapsed_without_inventing_changes(self):
        agent = agent_result("重复运行得到完全相同的结论。", 1.25, [
            tool_call(1, "read_file", {"path": "README.md"}),
            tool_call(2, "read_file", {"path": "README.md"}),
        ])
        before_path = write_run(self.runs_directory, "before", agent)
        after_path = write_run(self.runs_directory, "after", agent)

        return_code, stdout, stderr = invoke_cli(before_path, after_path)

        self.assertEqual(0, return_code, stdout + stderr)
        self.assertEqual("", stderr)
        self.assertRegex(stdout, r"最终回答[^\n]*(?:相同|一致|无差异|未变)")
        self.assertRegex(stdout, r"(?:序列|调用顺序)[^\n]*(?:相同|一致|无差异|未变)")
        self.assertRegex(stdout, r"read_file[^\n]*\b2\b[^\n]*\b2\b[^\n]*\+?0\b")
        self.assertRegex(stdout, r"(?:差值|差异|变化)[^\n]*[+−-]?0(?:\.0+)?\s*(?:秒|s)")
        self.assertRegex(stdout, r"新增调用[^\n]*无")
        self.assertRegex(stdout, r"移除调用[^\n]*无")

    def test_cli_reports_missing_optional_fields_without_a_traceback(self):
        before = {"name": "code_scout", "status": "complete"}
        after = agent_result("只有本次运行保留了最终回答。", 0.75, [])
        before_path = write_run(self.runs_directory, "before", before)
        after_path = write_run(self.runs_directory, "after", after)

        return_code, stdout, stderr = invoke_cli(before_path, after_path)

        self.assertEqual(0, return_code, stdout + stderr)
        self.assertIn(after["answer"], stdout)
        self.assertRegex(stdout, r"缺失|未记录|未提供|不可用|暂无")
        self.assertIn("耗时", stdout)
        self.assertIn("不可比较", stdout)
        self.assertNotRegex(stdout, r"耗时差值[^\n]*[+−-]?\d+(?:\.\d+)?\s*(?:秒|s)")
        self.assertNotIn("Traceback", stdout + stderr)
        self.assertNotRegex(stdout, r"\b(?:None|NaN|nan)\b")

    def test_cli_does_not_treat_missing_events_as_zero_tool_calls(self):
        before = {
            "name": "code_scout",
            "status": "complete",
            "answer": "基线回答",
            "elapsed_seconds": 1.0,
        }
        after = agent_result("当前回答", 1.5, [tool_call(1, "read_file", {})])
        before_path = write_run(self.runs_directory, "before", before)
        after_path = write_run(self.runs_directory, "after", after)

        return_code, stdout, stderr = invoke_cli(before_path, after_path)

        self.assertEqual(0, return_code, stdout + stderr)
        self.assertEqual("", stderr)
        self.assertIn("不可比较", stdout)
        self.assertIn("基线工具序列：不可比较（未记录 events）", stdout)
        self.assertRegex(stdout, r"events|工具调用")
        self.assertNotRegex(stdout, r"基线\s+0\s*次")
        self.assertNotRegex(stdout, r"read_file[^\n]*\b0\s*→\s*1\b")
        self.assertNotRegex(stdout, r"新增调用[^\n]*read_file")
        self.assertNotIn("Traceback", stdout + stderr)

    def test_cli_does_not_treat_invalid_elapsed_metrics_as_zero(self):
        for elapsed in (None, True, -1.0, "1.25"):
            with self.subTest(elapsed=elapsed):
                before_path = write_run(
                    self.runs_directory, "before", agent_result("相同回答", elapsed, [])
                )
                after_path = write_run(
                    self.runs_directory, "after", agent_result("相同回答", 0.75, [])
                )

                return_code, stdout, stderr = invoke_cli(before_path, after_path)

                self.assertEqual(0, return_code, stdout + stderr)
                self.assertEqual("", stderr)
                self.assertIn("不可比较", stdout)
                self.assertNotRegex(stdout, r"耗时差值[^\n]*[+−-]?\d+(?:\.\d+)?\s*(?:秒|s)")
                self.assertNotIn("Traceback", stdout + stderr)

    def test_cli_explains_a_missing_saved_run(self):
        before_path = write_run(
            self.runs_directory, "before", agent_result("已保存的回答。", 1.0, [])
        )
        missing_path = self.runs_directory / "不存在的记录.json"

        return_code, stdout, stderr = invoke_cli(before_path, missing_path)

        self.assertNotEqual(0, return_code)
        self.assertEqual("", stdout)
        self.assertRegex(stderr, r"不存在|未找到|缺失|无法读取|找不到|比较失败")
        self.assertNotIn("Traceback", stdout + stderr)

    def test_cli_rejects_different_tasks_without_writing_a_report(self):
        agent = agent_result("不应比较不同任务。", 1.0, [])
        before_path = write_run(self.runs_directory, "before", agent)
        after_path = write_run(
            self.runs_directory, "after", agent, task="这是另一个任务。"
        )
        markdown_output = self.runs_directory / "不应生成.md"

        return_code, stdout, stderr = invoke_cli(
            before_path, after_path, markdown_output=markdown_output
        )

        self.assertNotEqual(0, return_code)
        self.assertEqual("", stdout)
        self.assertRegex(stderr, r"任务|task|比较失败")
        self.assertFalse(markdown_output.exists())
        self.assertNotIn("Traceback", stdout + stderr)

    def test_cli_rejects_malformed_json_without_writing_a_report(self):
        before_path = write_run(
            self.runs_directory, "before", agent_result("基线回答", 1.0, [])
        )
        after_path = self.runs_directory / "after.json"
        after_path.write_text('{"task": "不完整的 JSON",', encoding="utf-8")
        markdown_output = self.runs_directory / "不应生成.md"

        return_code, stdout, stderr = invoke_cli(
            before_path, after_path, markdown_output=markdown_output
        )

        self.assertNotEqual(0, return_code)
        self.assertEqual("", stdout)
        self.assertRegex(stderr, r"JSON|比较失败")
        self.assertFalse(markdown_output.exists())
        self.assertNotIn("Traceback", stdout + stderr)


if __name__ == "__main__":
    unittest.main()
