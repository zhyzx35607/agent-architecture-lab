import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from architecture_backend.run_trends import summarize_architecture_trends

ARCHITECTURE_ID = "01-stategraph-agent"


def write_comparison(
    history_root: Path,
    directory_name: str,
    recorded_at_utc: str | None,
    results: dict[str, object],
) -> None:
    comparison_directory = history_root / directory_name
    comparison_directory.mkdir(parents=True)
    comparison = {
        "recorded_at_utc": recorded_at_utc,
        "results": results,
    }
    (comparison_directory / "comparison.json").write_text(
        json.dumps(comparison),
        encoding="utf-8",
    )


class ArchitectureRunTrendsTests(TestCase):
    def test_missing_and_invalid_numeric_values_are_excluded_from_aggregates(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            write_comparison(
                history_root,
                "run-1",
                "2025-01-01T00:00:00Z",
                {
                    ARCHITECTURE_ID: {
                        "completion_status": "已完成",
                        "output_correctness": "正确",
                        "tool_calls": 4,
                        "execution_steps": 2,
                        "event_count": 3,
                        "elapsed_ms": 12.5,
                        "model_calls": 0,
                    },
                },
            )
            write_comparison(
                history_root,
                "run-2",
                "2025-01-02T00:00:00Z",
                {
                    ARCHITECTURE_ID: {
                        "completion_status": "失败",
                        "output_correctness": "错误",
                        "tool_calls": True,
                        "execution_steps": -1,
                        "event_count": "7",
                        "elapsed_ms": float("inf"),
                    },
                },
            )

            summary = summarize_architecture_trends(history_root, ARCHITECTURE_ID)

        architecture = summary["architectures"][0]
        self.assertEqual(architecture["run_count"], 2)
        self.assertEqual(architecture["completion_rate"], 0.5)
        self.assertEqual(architecture["correctness_rate"], 0.5)
        self.assertEqual(architecture["metrics"]["tool_calls"], {
            "count": 1,
            "total": 4,
            "average": 4.0,
            "min": 4,
            "max": 4,
        })
        self.assertEqual(architecture["metrics"]["elapsed_ms"]["count"], 1)
        self.assertEqual(architecture["metrics"]["elapsed_ms"]["average"], 12.5)
        self.assertEqual(
            architecture["metrics"]["execution_steps"],
            {"count": 1, "total": 2, "average": 2.0, "min": 2, "max": 2},
        )
        self.assertEqual(
            architecture["metrics"]["event_count"],
            {"count": 1, "total": 3, "average": 3.0, "min": 3, "max": 3},
        )
        self.assertEqual(
            architecture["metrics"]["model_calls"],
            {"count": 1, "total": 0, "average": 0.0, "min": 0, "max": 0},
        )
        self.assertEqual(architecture["runs"][1]["tool_calls"], None)
        self.assertEqual(architecture["runs"][1]["elapsed_ms"], None)

    def test_runs_are_sorted_by_utc_timestamp_then_relative_path(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            records = (
                ("z-last", "2025-01-01T00:00:00Z"),
                ("b-tie", "2025-01-02T00:00:00+00:00"),
                ("a-tie", "2025-01-02T01:00:00+01:00"),
                ("missing-date", None),
                ("invalid-date", "not-a-date"),
                ("a-first", "2024-12-31T23:30:00-01:00"),
            )
            for directory_name, recorded_at_utc in records:
                write_comparison(
                    history_root,
                    directory_name,
                    recorded_at_utc,
                    {ARCHITECTURE_ID: {"task": directory_name}},
                )

            summary = summarize_architecture_trends(history_root, ARCHITECTURE_ID)

        run_paths = [run["comparison_file"] for run in summary["architectures"][0]["runs"]]
        self.assertEqual(run_paths, [
            "z-last/comparison.json",
            "a-first/comparison.json",
            "a-tie/comparison.json",
            "b-tie/comparison.json",
            "invalid-date/comparison.json",
            "missing-date/comparison.json",
        ])

    def test_empty_history_and_empty_comparison_results(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            empty_history = summarize_architecture_trends(history_root)
            write_comparison(history_root, "empty-run", "2025-01-01T00:00:00Z", {})
            empty_records = summarize_architecture_trends(history_root)
            filtered_empty = summarize_architecture_trends(history_root, ARCHITECTURE_ID)

        self.assertEqual(empty_history["history_file_count"], 0)
        self.assertEqual(empty_history["architectures"], [])
        self.assertEqual(empty_records["history_file_count"], 1)
        self.assertEqual(empty_records["architectures"], [])
        architecture = filtered_empty["architectures"][0]
        self.assertEqual(architecture["run_count"], 0)
        self.assertIsNone(architecture["completion_rate"])
        self.assertIsNone(architecture["correctness_rate"])
        self.assertTrue(all(
            metric["count"] == 0 and metric["average"] is None
            for metric in architecture["metrics"].values()
        ))
