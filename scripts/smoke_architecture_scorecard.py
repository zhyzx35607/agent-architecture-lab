#!/usr/bin/env python3
"""用真实架构比较记录检查评分卡 CLI 和 Markdown 导出。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

ROOT = Path(__file__).resolve().parents[1]
COMPARE_CLI = ROOT / "scripts" / "compare_architectures.py"
SCORECARD_CLI = ROOT / "scripts" / "architecture_run_scorecard.py"
ARCHITECTURE_ID = "01-stategraph-agent"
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
    if result.get("completion_status") != "已完成":
        raise RuntimeError("真实比较记录没有显示已完成状态")
    if result.get("output_correctness") != "正确":
        raise RuntimeError("真实比较记录没有显示正确的产物状态")
    if not comparison.get("recorded_at_utc"):
        raise RuntimeError("真实比较记录缺少记录时间")
    for metric in METRICS:
        value = result.get(metric)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise RuntimeError(f"真实比较记录没有有效的 {metric} 指标")
    return comparison


def _check_terminal_output(output: str, stats: dict[str, object]) -> None:
    required_text = (
        ARCHITECTURE_ID,
        "历史运行次数：1",
        "总体判定：达标",
        "完成率：实际 100.0%，目标 100.0%，达标",
        "产物正确率：实际 100.0%，目标 100.0%，达标",
        "达标记录 1 / 1",
        "未达标项：无",
        "参考指标（仅供参考，不参与判定）",
    )
    for expected in required_text:
        if expected not in output:
            raise RuntimeError(f"终端评分卡没有显示预期内容：{expected}")

    for metric, label in METRICS.items():
        prefix = f"{label}：有效记录 1 条，平均值 "
        if prefix not in output:
            raise RuntimeError(f"终端评分卡没有显示 {label} 的有效记录数和平均值")
        value = stats[metric]
        formatted = f"{value:.3f}" if metric == "elapsed_ms" else str(value)
        if f"{prefix}{formatted}" not in output:
            raise RuntimeError(f"终端评分卡没有显示真实 {label} 平均值 {formatted}")


def _check_markdown(path: Path, comparison: dict[str, object], stats: dict[str, object]) -> None:
    if not path.is_file():
        raise RuntimeError("评分卡 CLI 没有写出 Markdown 文件")
    report = path.read_text(encoding="utf-8")
    required_text = (
        "# 架构运行评分卡",
        "## 目标检查",
        "| 评估项 | 实际值 | 目标值 | 达标状态 |",
        "完成率",
        "产物正确率",
        "100.0%",
        "未达标项：无",
        "## 参考指标",
        "仅供参考",
        "不参与判定",
        "历史记录数：1",
    )
    for expected in required_text:
        if expected not in report:
            raise RuntimeError(f"Markdown 评分卡没有显示预期内容：{expected}")

    for metric, label in METRICS.items():
        if label not in report:
            raise RuntimeError(f"Markdown 评分卡没有显示指标 {label}")
        value = stats[metric]
        formatted = f"{value:.3f}" if metric == "elapsed_ms" else str(value)
        if formatted not in report:
            raise RuntimeError(f"Markdown 评分卡没有显示真实 {label} 值 {formatted}")
    if "## 运行记录" in report:
        raise RuntimeError("Markdown 评分卡应保持一页式摘要，不展开逐条运行记录")


def main() -> int:
    with TemporaryDirectory(
        prefix="architecture-scorecard-smoke-",
        dir=gettempdir(),
    ) as temporary:
        workspace = Path(temporary)
        history_directory = workspace / "history"
        history_directory.mkdir()
        record_directory = history_directory / "real-run"
        comparison = _create_comparison_record(record_directory)
        stats = comparison["results"][ARCHITECTURE_ID]

        markdown_path = workspace / "scorecard.md"
        result = _run([
            sys.executable,
            "-X",
            "utf8",
            str(SCORECARD_CLI),
            ARCHITECTURE_ID,
            "--history-dir",
            str(history_directory),
            "--export-markdown",
            str(markdown_path),
        ])
        _check_terminal_output(result.stdout + result.stderr, stats)
        _check_markdown(markdown_path, comparison, stats)

    print("架构评分卡端到端冒烟检查通过：真实运行记录、目标判定、参考指标和 Markdown 导出均已验证。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
        raise SystemExit(f"架构评分卡冒烟检查失败：{error}") from None
