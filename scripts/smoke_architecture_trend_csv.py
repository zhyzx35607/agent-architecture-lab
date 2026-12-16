#!/usr/bin/env python3
"""通过架构趋势 CLI 验证 CSV 导出。"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "architecture_run_trends.py"
CSV_COLUMNS = (
    "architecture_id",
    "run_id",
    "comparison_file",
    "recorded_at_utc",
    "started_at_utc",
    "task",
    "completion_status",
    "output_correctness",
    "tool_calls",
    "execution_steps",
    "event_count",
    "model_calls",
    "elapsed_ms",
)


def main() -> int:
    with TemporaryDirectory(prefix="architecture-trend-csv-") as temporary:
        workspace = Path(temporary)
        history = workspace / "history" / "run-001"
        history.mkdir(parents=True)
        recorded_at = "2025-01-02T03:04:05+00:00"
        started_at = "2025-01-02T03:03:00+00:00"
        task = 'CSV fixture, with "quoted" text'
        comparison = {
            "recorded_at_utc": recorded_at,
            "results": {
                "01-stategraph-agent": {
                    "started_at_utc": started_at,
                    "task": task,
                    "completion_status": "已完成",
                    "output_correctness": "正确",
                    "tool_calls": 4,
                    "execution_steps": 2,
                    "event_count": 3,
                    "model_calls": 1,
                    "elapsed_ms": 12.5,
                },
            },
        }
        (history / "comparison.json").write_text(
            json.dumps(comparison, ensure_ascii=False), encoding="utf-8"
        )

        csv_path = workspace / "trends.csv"
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(CLI),
                "--history-dir",
                str(history.parent),
                "--export-csv",
                str(csv_path),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        if result.returncode:
            raise RuntimeError(
                f"趋势 CLI 退出码为 {result.returncode}：{result.stdout}{result.stderr}"
            )

        with csv_path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            if reader.fieldnames != list(CSV_COLUMNS):
                raise RuntimeError(f"CSV 字段或顺序错误：{reader.fieldnames!r}")
            rows = list(reader)

        expected_row = {
            "architecture_id": "01-stategraph-agent",
            "run_id": "run-001",
            "comparison_file": "run-001/comparison.json",
            "recorded_at_utc": recorded_at,
            "started_at_utc": started_at,
            "task": task,
            "completion_status": "已完成",
            "output_correctness": "正确",
            "tool_calls": "4",
            "execution_steps": "2",
            "event_count": "3",
            "model_calls": "1",
            "elapsed_ms": "12.5",
        }
        if rows != [expected_row]:
            raise RuntimeError(f"CSV 内容错误：{rows!r}")

    print("架构趋势 CSV 冒烟检查通过：真实 CLI 导出字段和值均已验证。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"架构趋势 CSV 冒烟检查失败：{error}") from None
