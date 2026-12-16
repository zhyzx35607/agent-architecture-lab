import csv
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from architecture_backend.run_trends import summarize_architecture_trends

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "architecture_run_trends.py"
ARCHITECTURE_ID = "01-stategraph-agent"
OTHER_ARCHITECTURE_ID = "02-agent-handoff-runtime"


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
    def test_csv_cli_exports_headers_run_ids_timestamps_and_metrics(self):
        with TemporaryDirectory() as temporary:
            working_directory = Path(temporary)
            history_root = working_directory / "history"
            history_root.mkdir()
            output_file = working_directory / "trends.csv"
            recorded_at = "2025-01-02T03:04:05Z"
            write_comparison(
                history_root,
                "run-001",
                recorded_at,
                {
                    ARCHITECTURE_ID: {
                        "task": "csv-fixture",
                        "completion_status": "已完成",
                        "output_correctness": "正确",
                        "tool_calls": 4,
                        "execution_steps": 2,
                        "event_count": 3,
                        "elapsed_ms": 12.5,
                        "model_calls": 1,
                    },
                    OTHER_ARCHITECTURE_ID: {
                        "task": "other-fixture",
                        "tool_calls": 8,
                        "execution_steps": 5,
                        "event_count": 7,
                        "elapsed_ms": 25.0,
                        "model_calls": 2,
                    },
                },
            )

            result = subprocess.run(
                [
                    sys.executable,
                    str(CLI),
                    "--history-dir", str(history_root),
                    "--export-csv", str(output_file),
                ],
                cwd=working_directory,
                env={**os.environ, "PYTHONUTF8": "1"},
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=10,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(ARCHITECTURE_ID, result.stdout)
            self.assertIn("按时间记录", result.stdout)
            self.assertIn(
                "时间（UTC） | 任务 | 完成状态 | 产物正确性 | 操作调用 | 执行步骤 | "
                "事件数 | 模型调用 | 耗时（毫秒）",
                result.stdout,
            )
            with output_file.open(encoding="utf-8-sig", newline="") as source:
                reader = csv.DictReader(source)
                headers = reader.fieldnames
                rows = list(reader)

        self.assertIsNotNone(headers)
        self.assertTrue({
            "architecture_id",
            "run_id",
            "recorded_at_utc",
            "tool_calls",
            "execution_steps",
            "event_count",
            "elapsed_ms",
            "model_calls",
        }.issubset(headers))
        run_id_header = next(
            (header for header in ("run_id", "comparison_file") if header in headers),
            None,
        )
        self.assertIsNotNone(run_id_header, headers)
        self.assertEqual(len(rows), 2)
        first_architecture_row = next(
            row for row in rows if row["architecture_id"] == ARCHITECTURE_ID
        )
        self.assertEqual(first_architecture_row["run_id"], "run-001")
        self.assertIn("run-001", first_architecture_row[run_id_header])
        self.assertEqual(first_architecture_row["recorded_at_utc"], recorded_at)
        self.assertEqual(first_architecture_row["tool_calls"], "4")
        self.assertEqual(first_architecture_row["execution_steps"], "2")
        self.assertEqual(first_architecture_row["event_count"], "3")
        self.assertEqual(first_architecture_row["elapsed_ms"], "12.5")
        self.assertEqual(first_architecture_row["model_calls"], "1")

    def test_csv_cli_filters_architecture(self):
        with TemporaryDirectory() as temporary:
            working_directory = Path(temporary)
            history_root = working_directory / "history"
            history_root.mkdir()
            output_file = working_directory / "filtered.csv"
            write_comparison(
                history_root,
                "run-002",
                "2025-01-03T00:00:00Z",
                {
                    ARCHITECTURE_ID: {"tool_calls": 4},
                    OTHER_ARCHITECTURE_ID: {"tool_calls": 8},
                },
            )

            result = subprocess.run(
                [
                    sys.executable,
                    str(CLI),
                    ARCHITECTURE_ID,
                    "--history-dir", str(history_root),
                    "--export-csv", str(output_file),
                ],
                cwd=working_directory,
                env={**os.environ, "PYTHONUTF8": "1"},
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=10,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            with output_file.open(encoding="utf-8-sig", newline="") as source:
                rows = list(csv.DictReader(source))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["architecture_id"], ARCHITECTURE_ID)

    def test_csv_cli_reports_empty_filtered_results(self):
        with TemporaryDirectory() as temporary:
            working_directory = Path(temporary)
            history_root = working_directory / "history"
            history_root.mkdir()
            output_file = working_directory / "empty.csv"
            write_comparison(
                history_root,
                "run-003",
                "2025-01-04T00:00:00Z",
                {OTHER_ARCHITECTURE_ID: {"tool_calls": 8}},
            )

            result = subprocess.run(
                [
                    sys.executable,
                    str(CLI),
                    ARCHITECTURE_ID,
                    "--history-dir", str(history_root),
                    "--export-csv", str(output_file),
                ],
                cwd=working_directory,
                env={**os.environ, "PYTHONUTF8": "1"},
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=10,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("请先运行 `python scripts/compare_architectures.py` 保存架构比较结果。", result.stdout)
            self.assertIn("没有可导出的架构运行记录", result.stdout)
            with output_file.open(encoding="utf-8-sig", newline="") as source:
                reader = csv.DictReader(source)
                self.assertIn("comparison_file", reader.fieldnames)
                self.assertEqual(list(reader), [])

    def test_csv_cli_exports_headers_when_history_directory_is_missing(self):
        with TemporaryDirectory() as temporary:
            working_directory = Path(temporary)
            history_root = working_directory / "missing-history"
            output_file = working_directory / "empty.csv"

            result = subprocess.run(
                [
                    sys.executable,
                    str(CLI),
                    "--history-dir", str(history_root),
                    "--export-csv", str(output_file),
                ],
                cwd=working_directory,
                env={**os.environ, "PYTHONUTF8": "1"},
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=10,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("没有可导出的架构运行记录", result.stdout)
            self.assertIn(
                "请先运行 `python scripts/compare_architectures.py` 保存架构比较结果。",
                result.stdout,
            )
            with output_file.open(encoding="utf-8-sig", newline="") as source:
                reader = csv.DictReader(source)
                self.assertIn("architecture_id", reader.fieldnames)
                self.assertIn("comparison_file", reader.fieldnames)
                self.assertEqual(list(reader), [])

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
