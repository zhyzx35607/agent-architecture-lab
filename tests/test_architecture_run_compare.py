import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from architecture_backend.run_compare import compare_architecture_runs

ARCHITECTURE_ID = "01-stategraph-agent"
OTHER_ARCHITECTURE_ID = "02-agent-handoff-runtime"


def write_comparison(
    history_root: Path,
    run_id: str,
    recorded_at_utc: str,
    results: dict[str, object],
) -> None:
    run_directory = history_root / run_id
    run_directory.mkdir(parents=True)
    (run_directory / "comparison.json").write_text(
        json.dumps({
            "task": f"task-{run_id}",
            "recorded_at_utc": recorded_at_utc,
            "results": results,
        }),
        encoding="utf-8",
    )


class ArchitectureRunCompareTests(TestCase):
    def test_compares_common_metrics_and_run_metadata(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            write_comparison(
                history_root,
                "first",
                "2025-01-01T00:00:00Z",
                {
                    ARCHITECTURE_ID: {
                        "display_name": "状态图 Agent",
                        "task": "first-task",
                        "started_at_utc": "2025-01-01T00:00:01Z",
                        "completion_status": "已完成",
                        "output_correctness": "正确",
                        "tool_calls": 3,
                        "execution_steps": 4,
                        "event_count": 5,
                        "elapsed_ms": 12.5,
                        "model_calls": 1,
                    },
                },
            )
            write_comparison(
                history_root,
                "second",
                "2025-01-02T00:00:00Z",
                {
                    ARCHITECTURE_ID: {
                        "display_name": "状态图 Agent",
                        "task": "second-task",
                        "started_at_utc": "2025-01-02T00:00:01Z",
                        "completion_status": "已完成",
                        "output_correctness": "正确",
                        "tool_calls": 2,
                        "execution_steps": 4,
                        "event_count": 6,
                        "elapsed_ms": 10,
                        "model_calls": 1,
                    },
                },
            )

            result = compare_architecture_runs(history_root, "first", "second")

        self.assertEqual(result["first"], {
            "run_id": "first",
            "recorded_at_utc": "2025-01-01T00:00:00Z",
            "task": "task-first",
        })
        comparison = result["comparisons"][0]
        self.assertEqual(comparison["architecture_id"], ARCHITECTURE_ID)
        self.assertEqual(comparison["display_name"], "状态图 Agent")
        self.assertEqual(comparison["first"]["task"], "first-task")
        self.assertEqual(comparison["first"]["metrics"]["elapsed_ms"], 12.5)
        self.assertEqual(comparison["common_metrics"], [
            "tool_calls", "execution_steps", "event_count", "elapsed_ms", "model_calls",
        ])
        self.assertEqual(comparison["metric_comparisons"]["tool_calls"], {
            "first": 3,
            "second": 2,
            "delta": -1,
        })
        self.assertEqual(comparison["first_only_metrics"], [])
        self.assertEqual(comparison["second_only_metrics"], [])

    def test_missing_and_invalid_metrics_are_not_common(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            write_comparison(history_root, "first", "first-date", {
                ARCHITECTURE_ID: {
                    "tool_calls": 3,
                    "execution_steps": 2.5,
                    "event_count": -1,
                    "elapsed_ms": 8,
                },
            })
            write_comparison(history_root, "second", "second-date", {
                ARCHITECTURE_ID: {
                    "tool_calls": True,
                    "execution_steps": 2,
                    "event_count": 1,
                    "elapsed_ms": float("inf"),
                    "model_calls": 0,
                },
            })

            comparison = compare_architecture_runs(
                history_root, "first", "second", ARCHITECTURE_ID
            )["comparisons"][0]

        self.assertEqual(comparison["common_metrics"], [])
        self.assertEqual(comparison["first_only_metrics"], ["tool_calls", "elapsed_ms"])
        self.assertEqual(
            comparison["second_only_metrics"],
            ["execution_steps", "event_count", "model_calls"],
        )
        self.assertIsNone(comparison["first"]["metrics"]["execution_steps"])
        self.assertIsNone(comparison["second"]["metrics"]["elapsed_ms"])

    def test_marks_architectures_present_on_only_one_side(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            write_comparison(history_root, "first", "first-date", {
                ARCHITECTURE_ID: {"tool_calls": 1},
            })
            write_comparison(history_root, "second", "second-date", {
                OTHER_ARCHITECTURE_ID: {"tool_calls": 2},
            })

            result = compare_architecture_runs(history_root, "first", "second")

        by_architecture = {item["architecture_id"]: item for item in result["comparisons"]}
        self.assertIsNone(by_architecture[ARCHITECTURE_ID]["second"])
        self.assertEqual(by_architecture[ARCHITECTURE_ID]["first_only_metrics"], ["tool_calls"])
        self.assertIsNone(by_architecture[OTHER_ARCHITECTURE_ID]["first"])
        self.assertEqual(by_architecture[OTHER_ARCHITECTURE_ID]["second_only_metrics"], ["tool_calls"])

    def test_rejects_invalid_run_ids_and_architecture_ids(self):
        with TemporaryDirectory() as temporary:
            history_root = Path(temporary)
            write_comparison(history_root, "first", "first-date", {})
            write_comparison(history_root, "second", "second-date", {})

            for invalid_run_id in ("../outside", "/absolute", ""):
                with (
                    self.subTest(run_id=invalid_run_id),
                    self.assertRaisesRegex(ValueError, "Invalid run id"),
                ):
                    compare_architecture_runs(history_root, invalid_run_id, "second")
            with self.assertRaisesRegex(ValueError, "Unknown architecture"):
                compare_architecture_runs(history_root, "first", "second", "unknown")
