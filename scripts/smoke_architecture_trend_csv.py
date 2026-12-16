#!/usr/bin/env python3
"""用本地架构运行记录检查趋势 CSV CLI。"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "architecture_run_trends.py"
ARCHITECTURES = ("01-stategraph-agent", "02-agent-handoff-runtime")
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
METRICS = ("tool_calls", "execution_steps", "event_count", "model_calls", "elapsed_ms")


def _write_run(history: Path, run_id: str, timestamp: str, offset: int) -> None:
    results = {}
    for index, architecture in enumerate(ARCHITECTURES, start=1):
        results[architecture] = {
            "started_at_utc": timestamp,
            "task": f"本地样例 {run_id}",
            "completion_status": "已完成",
            "output_correctness": "正确",
            "tool_calls": offset + index,
            "execution_steps": offset + index + 1,
            "event_count": offset + index + 2,
            "model_calls": index,
            "elapsed_ms": float(offset * 10 + index),
        }
    directory = history / run_id
    directory.mkdir(parents=True)
    (directory / "comparison.json").write_text(
        json.dumps({"recorded_at_utc": timestamp, "results": results}, ensure_ascii=False),
        encoding="utf-8",
    )


def _export(history: Path, destination: Path, architecture: str | None = None) -> str:
    command = [sys.executable, "-X", "utf8", str(CLI)]
    if architecture:
        command.append(architecture)
    command.extend(["--history-dir", str(history), "--export-csv", str(destination)])
    result = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    output = result.stdout + result.stderr
    if result.returncode:
        raise RuntimeError(f"趋势 CLI 退出码为 {result.returncode}：{output}")
    return output


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        return reader.fieldnames or [], list(reader)


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    with TemporaryDirectory(prefix="architecture-trend-csv-", dir=gettempdir()) as temporary:
        workspace = Path(temporary)
        history = workspace / "history"
        history.mkdir()
        timestamps = ("2025-01-02T03:04:05+00:00", "2025-01-03T03:04:05+00:00")
        for index, timestamp in enumerate(timestamps, start=1):
            _write_run(history, f"run-{index:03}", timestamp, index * 10)

        full_csv = workspace / "trends.csv"
        terminal_output = _export(history, full_csv)
        columns, rows = _read_csv(full_csv)
        _check(columns == list(CSV_COLUMNS), f"CSV 字段或顺序错误：{columns!r}")
        _check(len(rows) == 4, f"应导出 4 条运行记录，实际为 {len(rows)} 条")
        _check("按时间记录" in terminal_output, "导出时没有保留终端趋势展示")
        expected_pairs = {
            (architecture, f"run-{index:03}")
            for architecture in ARCHITECTURES
            for index in (1, 2)
        }
        actual_pairs = {(row["architecture_id"], row["run_id"]) for row in rows}
        _check(actual_pairs == expected_pairs, "CSV 方案或运行标识与历史记录不符")
        for row in rows:
            index = int(row["run_id"].split("-")[1])
            architecture_index = ARCHITECTURES.index(row["architecture_id"]) + 1
            _check(row["comparison_file"] == f"{row['run_id']}/comparison.json", "比较记录路径错误")
            _check(row["recorded_at_utc"] == timestamps[index - 1], "记录时间错误")
            _check(row["tool_calls"] == str(index * 10 + architecture_index), "工具调用指标错误")
            _check(all(row[metric] for metric in METRICS), "CSV 指标列缺少可用值")

        filtered_csv = workspace / "filtered.csv"
        filtered_output = _export(history, filtered_csv, ARCHITECTURES[0])
        filtered_columns, filtered_rows = _read_csv(filtered_csv)
        _check(filtered_columns == columns, "筛选导出的 CSV 字段不一致")
        _check(
            len(filtered_rows) == 2
            and {row["architecture_id"] for row in filtered_rows} == {ARCHITECTURES[0]}
            and ARCHITECTURES[0] in filtered_output,
            "方案筛选没有生效",
        )

        empty_history = workspace / "empty-history"
        empty_history.mkdir()
        empty_csv = workspace / "empty.csv"
        empty_output = _export(empty_history, empty_csv)
        empty_columns, empty_rows = _read_csv(empty_csv)
        _check(empty_columns == columns and not empty_rows, "空结果应保留表头且无数据行")
        _check("没有可导出的架构运行记录" in empty_output, "空结果缺少明确提示")

    print("架构趋势 CSV 冒烟检查通过：字段、运行记录、方案筛选和空结果均已验证。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
        raise SystemExit(f"架构趋势 CSV 冒烟检查失败：{error}") from None
