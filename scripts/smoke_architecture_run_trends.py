#!/usr/bin/env python3
"""用真实架构比较记录检查运行趋势 CLI。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

ROOT = Path(__file__).resolve().parents[1]
COMPARE_CLI = ROOT / "scripts" / "compare_architectures.py"
TRENDS_CLI = ROOT / "scripts" / "architecture_run_trends.py"
ARCHITECTURE_ID = "01-stategraph-agent"
METRIC = "elapsed_ms"


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    if result.returncode:
        output = (result.stdout + result.stderr).strip()
        raise RuntimeError(
            f"命令以退出码 {result.returncode} 结束：{command!r}\n{output}"
        )
    return result


def _create_comparison_record(directory: Path) -> dict[str, object]:
    _run([
        sys.executable,
        "-X",
        "utf8",
        str(COMPARE_CLI),
        "--output-dir",
        str(directory),
    ])

    comparison_path = directory / "comparison.json"
    stats_path = directory / ARCHITECTURE_ID / "stats.json"
    if not comparison_path.is_file() or not stats_path.is_file():
        raise RuntimeError("真实架构比较 CLI 没有写出 comparison.json 和 stats.json")

    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    result = comparison.get("results", {}).get(ARCHITECTURE_ID)
    if result != stats:
        raise RuntimeError("真实比较记录中的 stats.json 与 comparison.json 不一致")
    elapsed_ms = stats.get(METRIC)
    if not isinstance(elapsed_ms, (int, float)) or elapsed_ms <= 0:
        raise RuntimeError("真实比较记录没有有效的 elapsed_ms 测量值")
    if not comparison.get("recorded_at_utc"):
        raise RuntimeError("真实比较记录缺少记录时间")
    return comparison


def _copy_record(source: Path, destination: Path) -> None:
    shutil.copytree(source, destination)


def _remove_elapsed_metric(directory: Path) -> None:
    comparison_path = directory / "comparison.json"
    stats_path = directory / ARCHITECTURE_ID / "stats.json"
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    stats = json.loads(stats_path.read_text(encoding="utf-8"))

    comparison_result = comparison["results"][ARCHITECTURE_ID]
    if METRIC not in comparison_result or METRIC not in stats:
        raise RuntimeError("缺失指标样例不能从真实记录中找到 elapsed_ms")
    del comparison_result[METRIC]
    del stats[METRIC]

    comparison_path.write_text(
        json.dumps(comparison, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    stats_path.write_text(
        json.dumps(stats, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _run_trends(history_directory: Path, architecture_id: str | None = ARCHITECTURE_ID) -> str:
    command = [
        sys.executable,
        "-X",
        "utf8",
        str(TRENDS_CLI),
    ]
    if architecture_id is not None:
        command.append(architecture_id)
    command.extend([
        "--history-dir",
        str(history_directory),
    ])
    result = _run(command)
    return result.stdout + result.stderr


def _check_multiple_runs(
    output: str,
    records: list[dict[str, object]],
) -> None:
    count_match = re.search(r"(?:运行次数|历史记录)[：:]\s*2\s*次", output)
    if count_match is None:
        raise RuntimeError("趋势结果没有显示两次真实运行的记录数")
    if ARCHITECTURE_ID not in output:
        raise RuntimeError("趋势结果没有标明所选架构")

    measurements = [
        record["results"][ARCHITECTURE_ID][METRIC]
        for record in records
    ]
    for measurement in measurements:
        formatted = f"{measurement:.3f}"
        if formatted not in output:
            raise RuntimeError(
                f"趋势结果没有显示真实 elapsed_ms 趋势值 {formatted}"
            )


def _check_missing_metric(output: str) -> None:
    if "实测耗时（毫秒）：无有效数据" not in output:
        raise RuntimeError("缺失 elapsed_ms 时没有显示该指标“无有效数据”")


def _check_empty_history(output: str) -> None:
    if "未找到架构运行记录" not in output:
        raise RuntimeError("空历史目录没有显示“未找到架构运行记录”提示")


def main() -> int:
    with TemporaryDirectory(prefix="architecture-run-trends-smoke-", dir=gettempdir()) as temporary:
        workspace = Path(temporary)
        history_directory = workspace / "history"
        history_directory.mkdir()

        records = []
        for index in range(2):
            record_directory = history_directory / f"run-{index + 1}"
            records.append(_create_comparison_record(record_directory))

        trend_output = _run_trends(history_directory)
        _check_multiple_runs(trend_output, records)

        missing_history = workspace / "history-with-missing-metric"
        missing_history.mkdir()
        for index in range(2):
            source = history_directory / f"run-{index + 1}"
            destination = missing_history / f"run-{index + 1}"
            _copy_record(source, destination)
        for index in range(2):
            _remove_elapsed_metric(missing_history / f"run-{index + 1}")
        missing_output = _run_trends(missing_history)
        _check_missing_metric(missing_output)

        empty_history = workspace / "empty-history"
        empty_history.mkdir()
        empty_output = _run_trends(empty_history, architecture_id=None)
        _check_empty_history(empty_output)

        missing_history = workspace / "history-not-created-yet"
        missing_output = _run_trends(missing_history, architecture_id=None)
        _check_empty_history(missing_output)

    print("架构运行趋势端到端冒烟检查通过：两次真实运行、缺失指标和空历史提示均已验证。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
        raise SystemExit(f"架构运行趋势冒烟检查失败：{error}") from None
