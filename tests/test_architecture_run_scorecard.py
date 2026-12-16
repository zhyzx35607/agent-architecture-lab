import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from architecture_backend.scorecard import (
    export_architecture_scorecard_markdown,
    generate_architecture_scorecard,
)

ARCHITECTURE_ID = "01-stategraph-agent"


def write_comparison(
    history_root: Path,
    run_id: str,
    result: dict[str, object],
) -> None:
    run_directory = history_root / run_id
    run_directory.mkdir(parents=True)
    (run_directory / "comparison.json").write_text(
        json.dumps({
            "recorded_at_utc": "2025-01-01T00:00:00Z",
            "results": {ARCHITECTURE_ID: result},
        }),
        encoding="utf-8",
    )


class ArchitectureRunScorecardTests(TestCase):
    def test_default_targets_gate_statuses_and_keep_metrics_as_reference(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            write_comparison(history_root, "run-001", {
                "task": "successful run",
                "completion_status": "已完成",
                "output_correctness": "正确",
                "tool_calls": 1000,
                "elapsed_ms": 2500,
            })

            scorecard = generate_architecture_scorecard(history_root, ARCHITECTURE_ID)
            report = export_architecture_scorecard_markdown(scorecard)

        self.assertEqual(scorecard["targets"], {
            "completion_rate": 1.0,
            "correctness_rate": 1.0,
        })
        self.assertTrue(scorecard["met"])
        self.assertEqual(scorecard["unmet_criteria"], [])
        self.assertEqual(scorecard["criteria"]["completion_rate"]["actual"], 1.0)
        self.assertEqual(scorecard["criteria"]["correctness_rate"]["actual"], 1.0)
        self.assertEqual(scorecard["reference_metrics"]["tool_calls"]["summary"]["average"], 1000)
        self.assertEqual(scorecard["reference_metrics"]["tool_calls"]["target"], "仅供参考")
        self.assertEqual(scorecard["reference_metrics"]["tool_calls"]["status"], "不参与判定")
        self.assertNotIn("weighted_score", scorecard)
        self.assertIn("仅供参考", report)
        self.assertIn("不参与判定", report)

    def test_custom_thresholds_compare_actual_rates_to_targets(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            write_comparison(history_root, "run-001", {
                "completion_status": "已完成",
                "output_correctness": "正确",
            })
            write_comparison(history_root, "run-002", {
                "completion_status": "失败",
                "output_correctness": "错误",
            })

            scorecard = generate_architecture_scorecard(
                history_root,
                ARCHITECTURE_ID,
                targets={"completion_rate": 0.5, "correctness_rate": 0.51},
            )

        self.assertEqual(scorecard["criteria"]["completion_rate"]["actual"], 0.5)
        self.assertTrue(scorecard["criteria"]["completion_rate"]["met"])
        self.assertEqual(scorecard["criteria"]["correctness_rate"]["actual"], 0.5)
        self.assertFalse(scorecard["criteria"]["correctness_rate"]["met"])
        self.assertFalse(scorecard["met"])
        self.assertEqual(scorecard["unmet_criteria"], ["correctness_rate"])

    def test_missing_statuses_remain_in_the_denominator(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            write_comparison(history_root, "run-001", {
                "completion_status": "已完成",
            })
            write_comparison(history_root, "run-002", {
                "output_correctness": "正确",
            })

            scorecard = generate_architecture_scorecard(history_root, ARCHITECTURE_ID)

        completion = scorecard["criteria"]["completion_rate"]
        correctness = scorecard["criteria"]["correctness_rate"]
        self.assertEqual(completion["actual"], 0.5)
        self.assertEqual(completion["met_runs"], 1)
        self.assertEqual(completion["recorded_runs"], 1)
        self.assertEqual(completion["total_runs"], 2)
        self.assertEqual(correctness["actual"], 0.5)
        self.assertEqual(correctness["met_runs"], 1)
        self.assertEqual(correctness["recorded_runs"], 1)
        self.assertEqual(correctness["total_runs"], 2)
        self.assertFalse(scorecard["met"])

    def test_empty_history_has_no_rate_or_overall_verdict(self):
        with TemporaryDirectory() as temporary:
            scorecard = generate_architecture_scorecard(Path(temporary), ARCHITECTURE_ID)
            report = export_architecture_scorecard_markdown(scorecard)

        self.assertEqual(scorecard["run_count"], 0)
        self.assertIsNone(scorecard["met"])
        self.assertEqual(scorecard["unmet_criteria"], [])
        for criterion in scorecard["criteria"].values():
            self.assertIsNone(criterion["actual"])
            self.assertIsNone(criterion["met"])
            self.assertEqual(criterion["total_runs"], 0)
        self.assertIn("无数据", report)
