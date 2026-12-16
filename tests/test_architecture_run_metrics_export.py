import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from architecture_backend.run_trends import (
    filter_architecture_trends,
    summarize_architecture_trends,
)

ARCHITECTURE_ID = "01-stategraph-agent"


def write_comparison(
    history_root: Path,
    directory_name: str,
    recorded_at_utc: str,
    result: dict[str, object],
) -> None:
    comparison_directory = history_root / directory_name
    comparison_directory.mkdir(parents=True)
    comparison = {
        "recorded_at_utc": recorded_at_utc,
        "results": {ARCHITECTURE_ID: result},
    }
    (comparison_directory / "comparison.json").write_text(
        json.dumps(comparison),
        encoding="utf-8",
    )


class ArchitectureRunMetricsExportTests(TestCase):
    def test_filter_uses_closed_interval_and_recalculates_summaries(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            runs = (
                ("before", "2025-01-01T23:59:59Z", 100, "失败", "错误", 100.0),
                ("start", "2025-01-02T00:00:00Z", 4, "已完成", "正确", 10.0),
                ("middle", "2025-01-02T12:00:00Z", 6, "失败", "错误", 20.0),
                ("end", "2025-01-03T00:00:00Z", 8, "已完成", "正确", 30.0),
                ("after", "2025-01-03T00:00:01Z", 100, "失败", "错误", 100.0),
            )
            for directory_name, timestamp, tool_calls, completion, correctness, elapsed in runs:
                write_comparison(
                    history_root,
                    directory_name,
                    timestamp,
                    {
                        "tool_calls": tool_calls,
                        "elapsed_ms": elapsed,
                        "completion_status": completion,
                        "output_correctness": correctness,
                    },
                )

            summary = summarize_architecture_trends(history_root, ARCHITECTURE_ID)
            filtered = filter_architecture_trends(
                summary,
                start_time="2025-01-02T01:00:00+01:00",
                end_time="2025-01-03T00:00:00Z",
            )

        architecture = filtered["architectures"][0]
        self.assertEqual(
            [run["run_id"] for run in architecture["runs"]],
            ["start", "middle", "end"],
        )
        self.assertEqual(architecture["run_count"], 3)
        self.assertAlmostEqual(architecture["completion_rate"], 2 / 3)
        self.assertAlmostEqual(architecture["correctness_rate"], 2 / 3)
        self.assertEqual(
            architecture["metrics"]["tool_calls"],
            {"count": 3, "total": 18, "average": 6.0, "min": 4, "max": 8},
        )
        self.assertEqual(
            architecture["metrics"]["elapsed_ms"],
            {"count": 3, "total": 60.0, "average": 20.0, "min": 10.0, "max": 30.0},
        )

    def test_date_only_end_includes_the_entire_utc_day(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            for directory_name, timestamp in (
                ("start-of-day", "2025-01-02T00:00:00Z"),
                ("end-of-day", "2025-01-02T23:59:59.999999Z"),
                ("next-day", "2025-01-03T00:00:00Z"),
            ):
                write_comparison(
                    history_root,
                    directory_name,
                    timestamp,
                    {"tool_calls": 1, "completion_status": "已完成"},
                )

            summary = summarize_architecture_trends(history_root, ARCHITECTURE_ID)
            filtered = filter_architecture_trends(summary, end_time="2025-01-02")

        self.assertEqual(
            [run["run_id"] for run in filtered["architectures"][0]["runs"]],
            ["start-of-day", "end-of-day"],
        )

    def test_filter_rejects_invalid_dates(self):
        summary = {"architectures": []}
        for bounds in (
            {"start_time": "not-a-date"},
            {"end_time": "2025-13-01T00:00:00Z"},
        ):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                filter_architecture_trends(summary, **bounds)

    def test_filter_rejects_reversed_interval(self):
        with self.assertRaises(ValueError):
            filter_architecture_trends(
                {"architectures": []},
                start_time="2025-01-02T00:00:00Z",
                end_time="2025-01-01T00:00:00Z",
            )

    def test_filter_preserves_architecture_with_zero_matching_runs(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            write_comparison(
                history_root,
                "only-run",
                "2025-01-02T00:00:00Z",
                {"tool_calls": 3, "completion_status": "已完成"},
            )
            summary = summarize_architecture_trends(history_root, ARCHITECTURE_ID)
            filtered = filter_architecture_trends(
                summary,
                start_time="2025-01-03T00:00:00Z",
            )

        self.assertEqual(len(filtered["architectures"]), 1)
        architecture = filtered["architectures"][0]
        self.assertEqual(architecture["architecture_id"], ARCHITECTURE_ID)
        self.assertEqual(architecture["run_count"], 0)
        self.assertEqual(architecture["runs"], [])
        self.assertIsNone(architecture["completion_rate"])
        self.assertIsNone(architecture["correctness_rate"])
        self.assertTrue(all(
            metric == {
                "count": 0,
                "total": None,
                "average": None,
                "min": None,
                "max": None,
            }
            for metric in architecture["metrics"].values()
        ))
