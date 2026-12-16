#!/usr/bin/env python3
"""端到端检查架构运行趋势的指标筛选与 CSV 导出。"""

from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "architecture_run_trends.py"
ARCHITECTURE_ID = "01-stategraph-agent"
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


def _write_comparison(
    history_directory: Path,
    run_id: str,
    recorded_at: str,
    metrics: dict[str, int | float],
) -> None:
    run_directory = history_directory / run_id
    run_directory.mkdir(parents=True)
    comparison = {
        "recorded_at_utc": recorded_at,
        "results": {
            ARCHITECTURE_ID: {
                "started_at_utc": recorded_at,
                "task": f"metrics export fixture {run_id}",
                "completion_status": "已完成",
                "output_correctness": "正确",
                **metrics,
            },
        },
    }
    (run_directory / "comparison.json").write_text(
        json.dumps(comparison, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(CLI), *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )


def _require_success(result: subprocess.CompletedProcess[str], context: str) -> str:
    output = result.stdout + result.stderr
    if result.returncode != 0:
        raise RuntimeError(
            f"{context}时 CLI 退出码为 {result.returncode}：{output.strip()}"
        )
    return output


def _read_csv(path: Path) -> tuple[list[str] | None, list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        return reader.fieldnames, list(reader)


def _check_filtered_export(
    output: str,
    csv_path: Path,
) -> None:
    if re.search(r"历史记录[：:]\s*2\s*次", output) is None:
        raise RuntimeError("时间范围筛选没有将历史记录数限制为两次")
    expected_summaries = (
        r"文件操作调用[：:]\s*1\s*/\s*2",
        r"实测耗时（毫秒）[：:]\s*2(?:\.000)?\s*/\s*25(?:\.0+)?",
    )
    for pattern in expected_summaries:
        if re.search(pattern, output) is None:
            raise RuntimeError(
                f"终端没有显示所选指标的筛选后汇总：{pattern}\n{output.strip()}"
            )
    if any(f"  {label}：" in output for label in ("执行步骤", "事件数", "模型调用")):
        raise RuntimeError("终端仍显示未选择的指标汇总")

    columns, rows = _read_csv(csv_path)
    expected_columns = (*CSV_COLUMNS[:8], "tool_calls", "elapsed_ms")
    if columns != list(expected_columns):
        raise RuntimeError(f"CSV 字段或顺序错误：{columns!r}")
    expected_rows = [
        {
            "architecture_id": ARCHITECTURE_ID,
            "run_id": "run-002",
            "comparison_file": "run-002/comparison.json",
            "recorded_at_utc": "2025-01-10T12:00:00+00:00",
            "started_at_utc": "2025-01-10T12:00:00+00:00",
            "task": "metrics export fixture run-002",
            "completion_status": "已完成",
            "output_correctness": "正确",
            "tool_calls": "2",
            "elapsed_ms": "20",
        },
        {
            "architecture_id": ARCHITECTURE_ID,
            "run_id": "run-003",
            "comparison_file": "run-003/comparison.json",
            "recorded_at_utc": "2025-01-20T12:00:00+00:00",
            "started_at_utc": "2025-01-20T12:00:00+00:00",
            "task": "metrics export fixture run-003",
            "completion_status": "已完成",
            "output_correctness": "正确",
            "tool_calls": "",
            "elapsed_ms": "30",
        },
    ]
    if rows != expected_rows:
        raise RuntimeError(f"筛选后的 CSV 行内容错误：{rows!r}")


def _check_no_matches(output: str, csv_path: Path) -> None:
    if not any(phrase in output for phrase in ("未找到", "没有符合", "无匹配", "没有匹配")):
        raise RuntimeError("无匹配筛选没有显示中文提示")
    if "记录" not in output:
        raise RuntimeError("无匹配筛选的中文提示没有说明运行记录")
    columns, rows = _read_csv(csv_path)
    if columns != list(CSV_COLUMNS) or rows:
        raise RuntimeError("无匹配筛选导出的 CSV 应仅包含字段标题")


def _check_invalid_metrics(result: subprocess.CompletedProcess[str]) -> None:
    output = result.stdout + result.stderr
    if result.returncode != 2:
        raise RuntimeError(f"无效指标筛选应以退出码 2 结束，实际为 {result.returncode}：{output}")
    if "指标" not in output or not any(word in output for word in ("无效", "未知", "不支持")):
        raise RuntimeError(f"无效指标筛选没有显示中文提示：{output.strip()}")


def _check_invalid_time(result: subprocess.CompletedProcess[str], context: str) -> None:
    output = result.stdout + result.stderr
    if result.returncode != 2:
        raise RuntimeError(f"{context}应以退出码 2 结束，实际为 {result.returncode}：{output}")
    if not any(word in output for word in ("时间", "日期", "--from", "--to")):
        raise RuntimeError(f"{context}没有显示中文时间筛选提示：{output.strip()}")


def main() -> int:
    with TemporaryDirectory(prefix="architecture-metrics-export-smoke-") as temporary:
        workspace = Path(temporary)
        history_directory = workspace / "history"
        history_directory.mkdir()
        _write_comparison(
            history_directory,
            "run-001",
            "2025-01-01T12:00:00+00:00",
            {"tool_calls": 1, "execution_steps": 2, "event_count": 3, "model_calls": 1, "elapsed_ms": 10},
        )
        _write_comparison(
            history_directory,
            "run-002",
            "2025-01-10T12:00:00+00:00",
            {"tool_calls": 2, "execution_steps": 4, "event_count": 5, "model_calls": 1, "elapsed_ms": 20},
        )
        _write_comparison(
            history_directory,
            "run-003",
            "2025-01-20T12:00:00+00:00",
            {"execution_steps": 6, "event_count": 7, "model_calls": 2, "elapsed_ms": 30},
        )
        _write_comparison(
            history_directory,
            "run-004",
            "2025-02-01T12:00:00+00:00",
            {"tool_calls": 4, "execution_steps": 8, "event_count": 9, "model_calls": 3, "elapsed_ms": 40},
        )

        filtered_csv = workspace / "filtered.csv"
        filtered = _run_cli(
            "--history-dir",
            str(history_directory),
            "--from",
            "2025-01-10T00:00:00Z",
            "--to",
            "2025-01-20",
            "--metrics",
            "tool_calls,elapsed_ms",
            "--export-csv",
            str(filtered_csv),
        )
        output = _require_success(filtered, "时间及指标筛选")
        _check_filtered_export(output, filtered_csv)

        no_match_csv = workspace / "no-match.csv"
        no_match = _run_cli(
            "--history-dir",
            str(history_directory),
            "--from",
            "2099-01-01",
            "--export-csv",
            str(no_match_csv),
        )
        no_match_output = _require_success(no_match, "无匹配筛选")
        _check_no_matches(no_match_output, no_match_csv)

        invalid = _run_cli(
            "--history-dir",
            str(history_directory),
            "--metrics",
            "not_a_metric",
        )
        _check_invalid_metrics(invalid)

        invalid_date = _run_cli(
            "--history-dir",
            str(history_directory),
            "--from",
            "not-a-date",
        )
        _check_invalid_time(invalid_date, "无效日期筛选")

        reversed_range = _run_cli(
            "--history-dir",
            str(history_directory),
            "--from",
            "2025-01-20",
            "--to",
            "2025-01-10",
        )
        _check_invalid_time(reversed_range, "反向日期范围筛选")

    print(
        "架构运行指标导出冒烟检查通过：时间范围、指标筛选、CSV run_id、"
        "无匹配及无效条件均已验证。"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"架构运行指标导出冒烟检查失败：{error}") from None
