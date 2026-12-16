#!/usr/bin/env python3
"""Exercise comparison report generation and re-export through the real CLI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "compare_architectures.py"
ARCHITECTURES = {
    "01-stategraph-agent": "状态图 Agent",
    "02-agent-handoff-runtime": "Agent 交接运行时",
}
REPORT_NAME = "comparison-report.md"


def _create_fixture(input_directory: Path) -> None:
    nested_directory = input_directory / "batch-one" / "nested"
    nested_directory.mkdir(parents=True)
    (nested_directory / "overview.md").write_text(
        "# Comparison smoke fixture\nNested Markdown sample.\n",
        encoding="utf-8",
    )
    (nested_directory / "records.csv").write_text(
        "kind,value\nsmoke,17\n",
        encoding="utf-8",
    )
    (input_directory / "notes.txt").write_text(
        "Local comparison smoke sample.\n",
        encoding="utf-8",
    )


def _run_cli(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(CLI), *arguments]
    result = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"CLI exited with status {result.returncode}: {result.stderr.strip()}"
        )
    return result


def _verify_report(run_directory: Path) -> str:
    comparison_path = run_directory / "comparison.json"
    if not comparison_path.is_file():
        raise RuntimeError("CLI did not create comparison.json")
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    if comparison.get("architectures") != list(ARCHITECTURES):
        raise RuntimeError("comparison.json did not record both architecture names")
    if comparison.get("input_digests_equal") is not True:
        raise RuntimeError("comparison.json did not confirm equal input digests")
    if comparison.get("winner") is not None:
        raise RuntimeError("comparison.json recorded an automatic winner")

    report_path = run_directory / REPORT_NAME
    if not report_path.is_file():
        raise RuntimeError(f"CLI did not create {REPORT_NAME}")
    report = report_path.read_text(encoding="utf-8")
    for architecture_name in ARCHITECTURES.values():
        if architecture_name not in report:
            raise RuntimeError(f"Markdown report omitted {architecture_name}")

    results = comparison.get("results")
    if not isinstance(results, dict):
        raise RuntimeError("comparison.json did not contain per-architecture results")
    for architecture_id in ARCHITECTURES:
        stats = results.get(architecture_id)
        if not isinstance(stats, dict):
            raise RuntimeError(f"comparison.json omitted results for {architecture_id}")
        if stats.get("completion_status") != "已完成":
            raise RuntimeError(f"{architecture_id} did not complete successfully")
        if stats.get("output_correctness") != "正确":
            raise RuntimeError(f"{architecture_id} did not produce correct outputs")
        for key in ("completion_status", "output_correctness"):
            if stats[key] not in report:
                raise RuntimeError(f"Markdown report omitted {key} for {architecture_id}")

    winner_note = comparison.get("winner_note")
    ranking_wordings = ("不自动判优", "不按耗时自动判胜")
    if not isinstance(winner_note, str) or not any(
        wording in winner_note for wording in ranking_wordings
    ) or not any(wording in report for wording in ranking_wordings):
        raise RuntimeError("Markdown report omitted the no-automatic-ranking wording")
    if "差异" not in report:
        raise RuntimeError("Markdown report omitted its differences")
    if "完成状态" not in report or "产物正确性" not in report:
        raise RuntimeError("Markdown report omitted key result labels")

    differing_metrics = (
        ("execution_steps", "执行步骤"),
        ("event_count", "事件数"),
        ("tool_calls", "工具调用"),
        ("elapsed_ms", "耗时"),
    )
    first_stats = results["01-stategraph-agent"]
    second_stats = results["02-agent-handoff-runtime"]
    for key, label in differing_metrics:
        first_value = first_stats.get(key)
        second_value = second_stats.get(key)
        if first_value != second_value:
            if (label not in report or str(first_value) not in report
                    or str(second_value) not in report):
                raise RuntimeError(f"Markdown report omitted the {label} difference")
            break
    else:
        raise RuntimeError("comparison.json did not contain a measurable difference")

    return report


def main() -> int:
    temporary_directory = os.environ.get("TMPDIR") or None
    with tempfile.TemporaryDirectory(
        prefix="comparison-report-export-smoke-",
        dir=temporary_directory,
    ) as temporary_path:
        temporary_root = Path(temporary_path)
        input_directory = temporary_root / "fixture"
        run_directory = temporary_root / "run"
        input_directory.mkdir()
        _create_fixture(input_directory)

        _run_cli([
            "--input-dir", str(input_directory),
            "--output-dir", str(run_directory),
        ])
        original_report = _verify_report(run_directory)
        (run_directory / REPORT_NAME).unlink()

        export_result = _run_cli([
            "--export-report",
            "--output-dir", str(run_directory),
        ])
        if "Markdown" not in export_result.stdout or REPORT_NAME not in export_result.stdout:
            raise RuntimeError("Report re-export stdout omitted Markdown or the report path")
        if _verify_report(run_directory) != original_report:
            raise RuntimeError("Report re-export changed the saved comparison results")
        if original_report not in export_result.stdout:
            raise RuntimeError("Report re-export did not display the Markdown report")

    print("冒烟断言通过：实跑比较、检查报告内容，并通过 CLI 重导出 Markdown 报告。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
