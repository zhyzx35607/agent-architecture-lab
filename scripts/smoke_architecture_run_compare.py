#!/usr/bin/env python3
"""用真实比较运行记录检查运行比较 CLI 和 Markdown 导出。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

ROOT = Path(__file__).resolve().parents[1]
INPUT_DIR = ROOT / "examples" / "architecture_comparison" / "input"
COMPARE_CLI = ROOT / "scripts" / "compare_architectures.py"
RUN_COMPARE_CLI = ROOT / "scripts" / "architecture_run_compare.py"
ARCHITECTURE_IDS = ("01-stategraph-agent", "02-agent-handoff-runtime")
METRICS = {
    "tool_calls": "文件操作调用",
    "execution_steps": "执行步骤",
    "event_count": "事件数",
    "elapsed_ms": "实测耗时（毫秒）",
    "model_calls": "模型调用",
}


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
        raise RuntimeError(f"命令以退出码 {result.returncode} 结束：{command!r}\n{output}")
    return result


def _create_real_record(record_directory: Path) -> dict[str, object]:
    _run([
        sys.executable,
        "-X",
        "utf8",
        str(COMPARE_CLI),
        "--input-dir",
        str(INPUT_DIR),
        "--output-dir",
        str(record_directory),
    ])

    comparison_path = record_directory / "comparison.json"
    if not comparison_path.is_file():
        raise RuntimeError(f"真实比较 CLI 没有生成 {comparison_path}")
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    if not isinstance(comparison, dict):
        raise TypeError("真实 comparison.json 顶层内容不是对象")
    if comparison.get("architectures") != list(ARCHITECTURE_IDS):
        raise RuntimeError("真实 comparison.json 没有记录预期的两种架构")
    results = comparison.get("results")
    if not isinstance(results, dict):
        raise TypeError("真实 comparison.json 缺少架构运行指标")
    for architecture_id in ARCHITECTURE_IDS:
        stats_path = record_directory / architecture_id / "stats.json"
        if not stats_path.is_file():
            raise RuntimeError(f"真实比较 CLI 没有生成 {stats_path}")
        stats = json.loads(stats_path.read_text(encoding="utf-8"))
        if results.get(architecture_id) != stats:
            raise RuntimeError(f"{architecture_id} 的 comparison.json 与 stats.json 不一致")
        if stats.get("completion_status") != "已完成" or stats.get("output_correctness") != "正确":
            raise RuntimeError(f"{architecture_id} 没有成功完成本地脱敏样例")
    return comparison


def _format_metric(value: float, metric: str) -> str:
    if metric == "elapsed_ms":
        return f"{value:.3f}"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _check_terminal_output(output: str, records: list[dict[str, object]]) -> None:
    for run_id in ("run-1", "run-2"):
        if run_id not in output:
            raise RuntimeError(f"运行比较终端输出没有显示 {run_id}")
    for architecture_id in ARCHITECTURE_IDS:
        if architecture_id not in output:
            raise RuntimeError(f"运行比较终端输出没有显示架构 {architecture_id}")
    for label in METRICS.values():
        if label not in output:
            raise RuntimeError(f"运行比较终端输出没有显示共同指标“{label}”")

    compared_metric_count = 0
    for architecture_id in ARCHITECTURE_IDS:
        first_result = records[0]["results"][architecture_id]
        second_result = records[1]["results"][architecture_id]
        for metric, label in METRICS.items():
            first = first_result.get(metric)
            second = second_result.get(metric)
            if not isinstance(first, (int, float)) or isinstance(first, bool):
                continue
            if not isinstance(second, (int, float)) or isinstance(second, bool):
                continue
            expected_line = (
                f"{label}：{_format_metric(first, metric)} → "
                f"{_format_metric(second, metric)}；"
                f"差值 {_format_metric(second - first, metric)}"
            )
            if expected_line not in output:
                raise RuntimeError(
                    f"终端输出未精确展示 {architecture_id} 的 {label} 数值及差值"
                )
            compared_metric_count += 1
    if not compared_metric_count:
        raise RuntimeError("真实运行记录没有可核验的共同数值指标")


def _check_markdown(markdown_path: Path, records: list[dict[str, object]]) -> None:
    if not markdown_path.is_file():
        raise RuntimeError("运行比较 CLI 没有生成 Markdown 文件")
    markdown = markdown_path.read_text(encoding="utf-8")
    if not markdown.strip():
        raise RuntimeError("Markdown 导出文件为空")
    for value in ("run-1", "run-2", *ARCHITECTURE_IDS):
        if value not in markdown:
            raise RuntimeError(f"Markdown 导出没有运行信息：{value}")
    if "指标" not in markdown or not any(line.count("|") >= 3 for line in markdown.splitlines()):
        raise RuntimeError("Markdown 导出没有指标表")
    for architecture_id in ARCHITECTURE_IDS:
        for metric, label in METRICS.items():
            first = records[0]["results"][architecture_id].get(metric)
            second = records[1]["results"][architecture_id].get(metric)
            if not isinstance(first, (int, float)) or isinstance(first, bool):
                continue
            if not isinstance(second, (int, float)) or isinstance(second, bool):
                continue
            expected_row = (
                f"| {label} | {_format_metric(first, metric)} | "
                f"{_format_metric(second, metric)} | "
                f"{_format_metric(second - first, metric)} |"
            )
            if expected_row not in markdown:
                raise RuntimeError(
                    f"Markdown 未精确展示 {architecture_id} 的 {label} 数值及差值"
                )
    missing_metric_row = "| 模型调用 | 0 | 无效/缺失 |"
    if missing_metric_row not in markdown:
        raise RuntimeError("Markdown 未将仅第一次运行有效的指标标为缺失")


def main() -> int:
    with TemporaryDirectory(prefix="architecture-run-compare-smoke-", dir=gettempdir()) as temporary:
        history_directory = Path(temporary) / "history"
        history_directory.mkdir()
        records = [
            _create_real_record(history_directory / run_id)
            for run_id in ("run-1", "run-2")
        ]
        second_results = records[1]["results"]
        if not isinstance(second_results, dict):
            raise TypeError("第二次真实运行记录缺少架构指标")
        second_result = second_results[ARCHITECTURE_IDS[0]]
        if not isinstance(second_result, dict):
            raise TypeError("第二次真实运行记录缺少预期架构")
        second_result["model_calls"] = None
        (history_directory / "run-2" / "comparison.json").write_text(
            json.dumps(records[1], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        markdown_path = Path(temporary) / "run-compare.md"
        result = _run([
            sys.executable,
            "-X",
            "utf8",
            str(RUN_COMPARE_CLI),
            "run-1",
            "run-2",
            "--history-dir",
            str(history_directory),
            "--export-markdown",
            str(markdown_path),
        ])
        terminal_output = result.stdout + result.stderr
        _check_terminal_output(terminal_output, records)
        if "模型调用：第一次 0；第二次无效/缺失" not in terminal_output:
            raise RuntimeError("终端输出未将仅第一次运行有效的指标标为缺失")
        _check_markdown(markdown_path, records)

    print("架构运行比较端到端冒烟检查通过：两次真实运行、终端差异和 Markdown 导出均已验证。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, TypeError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
        raise SystemExit(f"架构运行比较冒烟检查失败：{error}") from None
