import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_architecture_lab.agent_comparison.core import compare_saved_runs


def _agent(name, tools=(), answer="回答", elapsed=1.0):
    return {
        "name": name,
        "answer": answer,
        "elapsed_seconds": elapsed,
        "events": [
            {"sequence": index, "kind": "tool_call", "data": {"name": tool}}
            for index, tool in enumerate(tools, 1)
        ],
    }


def _report(identifier, agents, task="检查本地仓库"):
    return {
        "version": 1,
        "id": identifier,
        "task": task,
        "created_at": "2026-12-23T12:00:00Z",
        "agents": agents,
    }


class SavedAgentComparisonTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="saved-agent-comparison-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.before_path = self.root / "before.json"
        self.after_path = self.root / "after.json"

    def _write(self, before, after):
        self.before_path.write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")
        self.after_path.write_text(json.dumps(after, ensure_ascii=False), encoding="utf-8")

    def _compare_agents(self, before, after):
        self._write(_report("baseline", before), _report("current", after))
        return compare_saved_runs(self.before_path, self.after_path)

    def test_metadata_preserves_original_identifiers_and_dates(self):
        result = self._compare_agents([_agent("reader")], [_agent("reader")])

        self.assertEqual(
            {
                "path": str(self.before_path),
                "id": "baseline",
                "task": "检查本地仓库",
                "created_at": "2026-12-23T12:00:00Z",
            },
            result["before"],
        )
        self.assertEqual("current", result["after"]["id"])
        self.assertEqual("2026-12-23T12:00:00Z", result["after"]["created_at"])
        self.assertEqual({"before", "after", "agents"}, set(result))

    def test_matches_exact_agent_names_independently_of_agent_order(self):
        result = self._compare_agents(
            [_agent("reader", answer="读取"), _agent("reviewer", answer="审查")],
            [_agent("reviewer", answer="审查"), _agent("reader", answer="读取")],
        )

        self.assertEqual(["reader", "reviewer"], [agent["name"] for agent in result["agents"]])
        self.assertTrue(all(agent["presence"] == "matched" for agent in result["agents"]))
        self.assertTrue(all(agent["answer"]["changed"] is False for agent in result["agents"]))

    def test_added_removed_and_case_sensitive_agent_names(self):
        result = self._compare_agents(
            [_agent("reader", ["read_file"]), _agent("shared")],
            [_agent("shared"), _agent("Reader", ["search_text"])],
        )

        removed, shared, added = result["agents"]
        self.assertEqual(["reader", "shared", "Reader"],
                         [agent["name"] for agent in result["agents"]])
        self.assertEqual("removed", removed["presence"])
        self.assertEqual("matched", shared["presence"])
        self.assertEqual("added", added["presence"])
        self.assertEqual("不可比较", removed["answer"]["status"])
        self.assertIsNone(removed["answer"]["changed"])
        self.assertEqual("不可比较", added["elapsed"]["status"])
        self.assertEqual(-1, removed["tools"]["count_delta"])
        self.assertEqual(1, added["tools"]["count_delta"])
        self.assertEqual([{"name": "read_file", "occurrence": 1, "before_position": 1}],
                         removed["tools"]["removed"])

    def test_task_must_match_exactly_without_trimming_or_case_folding(self):
        for task in ("另一任务", "检查本地仓库 ", "检查本地仓库\n"):
            with self.subTest(task=task):
                self._write(_report("baseline", [], "检查本地仓库"),
                            _report("current", [], task))
                with self.assertRaisesRegex(ValueError, "task 必须完全相同"):
                    compare_saved_runs(self.before_path, self.after_path)

    def test_repeated_tools_are_paired_by_occurrence_and_keep_event_order(self):
        before = _agent("reader", ["read_file", "search_text", "read_file"])
        after = _agent("reader", ["read_file", "read_file", "search_text", "read_file"])
        before["events"][0]["sequence"] = 100
        before["events"][1]["sequence"] = 1
        before["events"].insert(1, {"kind": "adapter", "data": {"name": "ignored"}})

        tools = self._compare_agents([before], [after])["agents"][0]["tools"]

        self.assertEqual(["read_file", "search_text", "read_file"], tools["before_sequence"])
        self.assertEqual(["read_file", "read_file", "search_text", "read_file"],
                         tools["after_sequence"])
        self.assertEqual(1, tools["count_delta"])
        self.assertEqual(
            [{"name": "read_file", "occurrence": 3, "after_position": 4}], tools["added"]
        )
        self.assertEqual([], tools["removed"])
        self.assertEqual(
            [
                {"name": "search_text", "occurrence": 1,
                 "before_position": 2, "after_position": 3},
                {"name": "read_file", "occurrence": 2,
                 "before_position": 3, "after_position": 2},
            ],
            tools["position_changes"],
        )
        self.assertEqual(
            [
                {"name": "read_file", "before": 2, "after": 3, "delta": 1},
                {"name": "search_text", "before": 1, "after": 1, "delta": 0},
            ],
            tools["counts"],
        )
        self.assertTrue(tools["order_changed"])

    def test_insertion_can_shift_positions_without_reordering_shared_tools(self):
        tools = self._compare_agents(
            [_agent("reader", ["read_file", "search_text"])],
            [_agent("reader", ["list_files", "read_file", "search_text"])],
        )["agents"][0]["tools"]

        self.assertTrue(tools["sequence_changed"])
        self.assertFalse(tools["order_changed"])
        self.assertEqual(2, len(tools["position_changes"]))
        self.assertEqual([{"name": "list_files", "occurrence": 1, "after_position": 1}],
                         tools["added"])

    def test_removal_of_duplicate_is_separate_from_position_changes(self):
        tools = self._compare_agents(
            [_agent("reader", ["read_file", "read_file", "search_text"])],
            [_agent("reader", ["read_file", "search_text"])],
        )["agents"][0]["tools"]

        self.assertEqual(-1, tools["count_delta"])
        self.assertEqual([{"name": "read_file", "occurrence": 2, "before_position": 2}],
                         tools["removed"])
        self.assertEqual(
            [{"name": "search_text", "occurrence": 1,
              "before_position": 3, "after_position": 2}],
            tools["position_changes"],
        )
        self.assertFalse(tools["order_changed"])

    def test_reordering_with_equal_counts_is_not_reported_as_additions_or_removals(self):
        tools = self._compare_agents(
            [_agent("reader", ["read_file", "search_text", "read_file"])],
            [_agent("reader", ["read_file", "read_file", "search_text"])],
        )["agents"][0]["tools"]

        self.assertEqual(0, tools["count_delta"])
        self.assertEqual([], tools["added"])
        self.assertEqual([], tools["removed"])
        self.assertTrue(tools["order_changed"])

    def test_identical_tools_and_no_calls_have_explicit_unchanged_results(self):
        for sequence in ([], ["read_file", "read_file"]):
            with self.subTest(sequence=sequence):
                tools = self._compare_agents(
                    [_agent("reader", sequence)], [_agent("reader", sequence)]
                )["agents"][0]["tools"]

                self.assertFalse(tools["sequence_changed"])
                self.assertFalse(tools["order_changed"])
                self.assertEqual(0, tools["count_delta"])
                self.assertEqual([], tools["position_changes"])
                self.assertEqual([], tools["added"])
                self.assertEqual([], tools["removed"])

    def test_answer_comparison_is_literal_and_does_not_judge_quality(self):
        for before_answer, after_answer, changed in (
            ("相同", "相同", False),
            ("", "", False),
            ("旧回答\n", "旧回答", True),
            ("较短", "一个较长的回答", True),
        ):
            with self.subTest(before=before_answer, after=after_answer):
                answer = self._compare_agents(
                    [_agent("reader", answer=before_answer)],
                    [_agent("reader", answer=after_answer)],
                )["agents"][0]["answer"]

                self.assertEqual(before_answer, answer["before"])
                self.assertEqual(after_answer, answer["after"])
                self.assertTrue(answer["comparable"])
                self.assertEqual(changed, answer["changed"])
                self.assertEqual("不同" if changed else "相同", answer["status"])

    def test_missing_or_invalid_answers_are_not_compared_as_empty_answers(self):
        for invalid in (None, 42, False, [], {}):
            with self.subTest(invalid=invalid):
                answer = self._compare_agents(
                    [_agent("reader", answer=invalid)], [_agent("reader", answer="")]
                )["agents"][0]["answer"]

                self.assertFalse(answer["comparable"])
                self.assertIsNone(answer["changed"])
                self.assertEqual("不可比较", answer["status"])

    def test_finite_nonnegative_elapsed_delta_is_current_minus_baseline(self):
        for before_elapsed, after_elapsed, delta in ((3.5, 2, -1.5), (0, 0, 0), (1, 4, 3)):
            with self.subTest(before=before_elapsed, after=after_elapsed):
                elapsed = self._compare_agents(
                    [_agent("reader", elapsed=before_elapsed)],
                    [_agent("reader", elapsed=after_elapsed)],
                )["agents"][0]["elapsed"]

                self.assertTrue(elapsed["comparable"])
                self.assertEqual(delta, elapsed["delta_seconds"])
                self.assertEqual("可比较", elapsed["status"])
                self.assertEqual("", elapsed["reason"])

    def test_invalid_elapsed_is_explicitly_incomparable_and_json_safe(self):
        invalid_values = (None, True, False, "1.5", -1, float("nan"), float("inf"),
                          float("-inf"), 10 ** 400, [], {})
        for invalid in invalid_values:
            for side in ("before", "after"):
                with self.subTest(invalid=invalid, side=side):
                    before = _agent("reader", elapsed=invalid if side == "before" else 1)
                    after = _agent("reader", elapsed=invalid if side == "after" else 1)
                    result = self._compare_agents([before], [after])
                    elapsed = result["agents"][0]["elapsed"]

                    self.assertFalse(elapsed["comparable"])
                    self.assertIsNone(elapsed["delta_seconds"])
                    self.assertIsNone(elapsed[f"{side}_seconds"])
                    self.assertEqual("不可比较", elapsed["status"])
                    self.assertIn("耗时缺失或不是有限非负数", elapsed["reason"])
                    json.dumps(result, ensure_ascii=False, allow_nan=False)

    def test_missing_elapsed_is_not_inferred_from_other_fields(self):
        before = _agent("reader")
        del before["elapsed_seconds"]
        before["duration_ms"] = 1000
        before["events"].append({"kind": "answer", "elapsed_seconds": 1})

        elapsed = self._compare_agents([before], [_agent("reader")])["agents"][0]["elapsed"]

        self.assertFalse(elapsed["comparable"])
        self.assertEqual("不可比较", elapsed["status"])
        self.assertIsNone(elapsed["before_seconds"])

    def test_elapsed_requires_integer_version_one_in_both_saved_reports(self):
        for invalid_version in (None, 0, 2, "1", 1.0, True, {}, []):
            for side in ("before", "after"):
                with self.subTest(version=invalid_version, side=side):
                    before = _report("baseline", [_agent("reader", elapsed=1)])
                    after = _report("current", [_agent("reader", elapsed=2)])
                    report = before if side == "before" else after
                    if invalid_version is None:
                        report.pop("version")
                    else:
                        report["version"] = invalid_version
                    self._write(before, after)

                    agent = compare_saved_runs(self.before_path, self.after_path)["agents"][0]
                    elapsed = agent["elapsed"]

                    self.assertFalse(elapsed["comparable"])
                    self.assertIsNone(elapsed["delta_seconds"])
                    self.assertEqual("不可比较", elapsed["status"])
                    self.assertIn("version", elapsed["reason"])
                    self.assertTrue(agent["answer"]["comparable"])
                    self.assertTrue(agent["tools"]["comparable"])

    def test_missing_file_directory_invalid_path_and_encoding_raise_value_error(self):
        self._write(_report("baseline", []), _report("current", []))
        invalid_utf8 = self.root / "invalid-utf8.json"
        invalid_utf8.write_bytes(b"\xff")
        for path in (self.root / "missing.json", self.root, None, "\x00", invalid_utf8):
            with self.subTest(path=path):
                with self.assertRaisesRegex(ValueError, "(无法读取|文件路径无效)"):
                    compare_saved_runs(path, self.after_path)
                with self.assertRaisesRegex(ValueError, "(无法读取|文件路径无效)"):
                    compare_saved_runs(self.before_path, path)

    def test_malformed_json_and_invalid_record_shapes_raise_value_error(self):
        self._write(_report("baseline", []), _report("current", []))
        for text in ("{", "[]", "null", "42", '{"task": "任务"}',
                     '{"task": "任务", "agents": {}}', '{"task": " ", "agents": []}'):
            with self.subTest(text=text):
                self.before_path.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "基线运行记录"):
                    compare_saved_runs(self.before_path, self.after_path)

    def test_duplicate_or_invalid_agent_names_raise_value_error(self):
        for agents in ([_agent("reader"), _agent("reader")], [{}], [None], [_agent(42)],
                       [_agent("")], [_agent(" \n")]):
            with self.subTest(agents=agents):
                self._write(_report("baseline", agents), _report("current", []))
                with self.assertRaisesRegex(ValueError, "Agent"):
                    compare_saved_runs(self.before_path, self.after_path)

    def test_invalid_event_shapes_raise_value_error_instead_of_silently_skipping_tools(self):
        invalid_events = (None, {}, [None], [{"kind": "tool_call"}],
                          [{"kind": "tool_call", "data": None}])
        for events in invalid_events:
            with self.subTest(events=events):
                agent = _agent("reader")
                agent["events"] = events
                self._write(_report("baseline", [agent]), _report("current", [_agent("reader")]))
                with self.assertRaises(ValueError):
                    compare_saved_runs(self.before_path, self.after_path)

    def test_unnamed_tool_calls_are_counted_and_call_data_is_preserved(self):
        before = _agent("reader")
        after = _agent("reader")
        before["events"] = [{
            "kind": "tool_call",
            "data": {"name": None, "arguments": None, "result": {"error": "invalid"}},
        }]
        after["events"] = [{
            "kind": "tool_call",
            "data": {"name": [], "arguments": None, "result": {"error": "invalid"}},
        }]

        tools = self._compare_agents([before], [after])["agents"][0]["tools"]

        self.assertEqual([None], tools["before_sequence"])
        self.assertEqual([None], tools["after_sequence"])
        self.assertEqual(1, tools["before_count"])
        self.assertEqual(1, tools["after_count"])
        self.assertFalse(tools["sequence_changed"])
        self.assertEqual([{"name": None, "arguments": None, "result": {"error": "invalid"}}],
                         tools["before_calls"])
        self.assertEqual([{"name": [], "arguments": None, "result": {"error": "invalid"}}],
                         tools["after_calls"])
        self.assertEqual([{"name": None, "before": 1, "after": 1, "delta": 0}],
                         tools["counts"])

    def test_optional_metadata_and_events_are_not_synthesized(self):
        self._write(
            {"task": "任务", "agents": [{"name": "reader"}]},
            {"task": "任务", "agents": []},
        )

        result = compare_saved_runs(str(self.before_path), str(self.after_path))

        self.assertIsNone(result["before"]["id"])
        self.assertIsNone(result["after"]["created_at"])
        self.assertIsNone(result["agents"][0]["tools"]["before_sequence"])

    def test_missing_events_are_unknown_not_zero_tool_calls(self):
        for side in ("before", "after"):
            with self.subTest(side=side):
                before = _agent("reader", ["read_file"])
                after = _agent("reader", ["read_file"])
                missing = before if side == "before" else after
                missing["trace"] = {"events": missing.pop("events")}

                tools = self._compare_agents([before], [after])["agents"][0]["tools"]

                self.assertIsNone(tools[f"{side}_sequence"])
                self.assertIsNone(tools[f"{side}_count"])
                self.assertIsNone(tools["count_delta"])
                self.assertFalse(tools["comparable"])
                self.assertEqual("不可比较", tools["status"])
                self.assertIn("未记录 events", tools["reason"])
                self.assertIsNone(tools["counts"][0][side])
                self.assertIsNone(tools["counts"][0]["delta"])
                self.assertEqual([], tools["added"])
                self.assertEqual([], tools["removed"])
                self.assertEqual([], tools["position_changes"])
                self.assertIsNone(tools["sequence_changed"])
                self.assertIsNone(tools["order_changed"])

    def test_both_missing_event_records_remain_incomparable(self):
        before = _agent("reader")
        after = _agent("reader")
        del before["events"]
        del after["events"]

        tools = self._compare_agents([before], [after])["agents"][0]["tools"]

        self.assertFalse(tools["comparable"])
        self.assertIsNone(tools["before_count"])
        self.assertIsNone(tools["after_count"])
        self.assertIsNone(tools["sequence_changed"])
        self.assertEqual([], tools["counts"])

    def test_comparison_does_not_write_files_or_run_agents(self):
        self._write(_report("baseline", [_agent("reader", ["read_file"])]),
                    _report("current", [_agent("reader", ["search_text"])]))
        before_contents = self.before_path.read_bytes()
        after_contents = self.after_path.read_bytes()
        original_entries = sorted(path.relative_to(self.root) for path in self.root.rglob("*"))

        with patch("agent_architecture_lab.agent_comparison.core.run_comparison") as run:
            with patch("agent_architecture_lab.agent_comparison.core._invoke") as invoke:
                compare_saved_runs(self.before_path, self.after_path)

        run.assert_not_called()
        invoke.assert_not_called()
        self.assertEqual(before_contents, self.before_path.read_bytes())
        self.assertEqual(after_contents, self.after_path.read_bytes())
        self.assertEqual(original_entries,
                         sorted(path.relative_to(self.root) for path in self.root.rglob("*")))


if __name__ == "__main__":
    unittest.main()
