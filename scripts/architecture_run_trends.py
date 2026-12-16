#!/usr/bin/env python3
"""查看本地架构比较记录中的运行趋势。"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HISTORY_DIRECTORY = ROOT / "results" / "architecture-comparison"
ARCHITECTURES = {
    "01-stategraph-agent": "状态图 Agent",
    "02-agent-handoff-runtime": "Agent 交接运行时",
}
METRIC_LABELS = {
    "tool_calls": "文件操作调用",
    "execution_steps": "执行步骤",
    "event_count": "事件数",
    "elapsed_ms": "实测耗时（毫秒）",
    "model_calls": "模型调用",
}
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


class ChineseArgumentParser(argparse.ArgumentParser):
    def format_help(self) -> str:
        return (
            super().format_help()
            .replace("usage:", "用法：", 1)
            .replace("positional arguments:", "位置参数：", 1)
            .replace("options:", "选项：", 1)
            .replace("optional arguments:", "选项：", 1)
            .replace("show this help message and exit", "显示此帮助信息并退出")
        )


def _parser() -> argparse.ArgumentParser:
    parser = ChineseArgumentParser(
        description="按架构方案汇总本地比较记录，并按时间列出历史运行指标。",
    )
    parser.add_argument(
        "architecture_id",
        nargs="?",
        choices=tuple(ARCHITECTURES),
        metavar="架构方案",
        help=(
            "只查看一个方案（01-stategraph-agent 或 02-agent-handoff-runtime）；"
            "省略时显示所有方案"
        ),
    )
    parser.add_argument(
        "--history-dir",
        type=Path,
        default=DEFAULT_HISTORY_DIRECTORY,
        metavar="目录",
        help="包含带时间戳比较结果目录的历史根目录（默认：results/architecture-comparison）",
    )
    parser.add_argument(
        "--export-csv",
        type=Path,
        metavar="文件",
        help="将每次运行及其指标导出为 CSV，同时保留终端趋势展示",
    )
    return parser


def _format_number(value: Any, metric: str | None = None) -> str:
    if value is None:
        return "—"
    if metric == "elapsed_ms":
        return f"{value:.3f}"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _format_rate(value: Any) -> str:
    if value is None:
        return "无数据"
    return f"{value * 100:.1f}%"


def _print_architecture_trend(architecture: dict[str, Any]) -> None:
    architecture_id = architecture["architecture_id"]
    display_name = architecture.get("display_name") or ARCHITECTURES.get(architecture_id, architecture_id)
    run_count = architecture.get("run_count", 0)
    print(f"\n{display_name}（{architecture_id}）")
    if not run_count:
        print("未找到该方案的架构运行记录。")
        return

    print(f"历史记录：{run_count} 次")
    print(
        f"完成率：{_format_rate(architecture.get('completion_rate'))}    "
        f"产物正确率：{_format_rate(architecture.get('correctness_rate'))}"
    )
    print("指标汇总（有效记录数 / 平均值 / 最小值 / 最大值）")
    metrics = architecture.get("metrics", {})
    for metric, label in METRIC_LABELS.items():
        summary = metrics.get(metric, {})
        count = summary.get("count", 0)
        if not count:
            print(f"  {label}：无有效数据")
            continue
        values = " / ".join(
            _format_number(summary.get(field), metric)
            for field in ("count", "average", "min", "max")
        )
        print(f"  {label}：{values}")

    print("按时间记录")
    print(
        "  时间（UTC） | 任务 | 完成状态 | 产物正确性 | 操作调用 | 执行步骤 | "
        "事件数 | 模型调用 | 耗时（毫秒）"
    )
    for run in architecture.get("runs", []):
        values = (
            run.get("recorded_at_utc") or "—",
            run.get("task") or "—",
            run.get("completion_status") or "—",
            run.get("output_correctness") or "—",
            _format_number(run.get("tool_calls"), "tool_calls"),
            _format_number(run.get("execution_steps"), "execution_steps"),
            _format_number(run.get("event_count"), "event_count"),
            _format_number(run.get("model_calls"), "model_calls"),
            _format_number(run.get("elapsed_ms"), "elapsed_ms"),
        )
        print("  " + " | ".join(str(value) for value in values))


def _export_csv(path: Path, architectures: list[dict[str, Any]]) -> int:
    row_count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for architecture in architectures:
            for run in architecture.get("runs", []):
                writer.writerow({
                    "architecture_id": architecture["architecture_id"],
                    **run,
                })
                row_count += 1
    return row_count


def _print_csv_export(path: Path, row_count: int) -> None:
    print(f"CSV 已导出到：{path}（{row_count} 条运行记录）。")
    if not row_count:
        print("没有可导出的架构运行记录，CSV 仅包含字段标题。")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    history_directory = args.history_dir.expanduser().resolve()
    export_path = args.export_csv.expanduser().resolve() if args.export_csv else None
    if not history_directory.exists():
        if export_path is not None:
            try:
                _export_csv(export_path, [])
            except (OSError, csv.Error) as error:
                print(f"导出架构运行趋势 CSV 失败：{error}", file=sys.stderr)
                return 2
            _print_csv_export(export_path, 0)
        print(f"在 {history_directory} 中未找到架构运行记录。")
        print("请先运行 `python scripts/compare_architectures.py` 保存架构比较结果。")
        return 0

    # This script is runnable directly from any working directory.
    sys.path.insert(0, str(ROOT))
    try:
        from architecture_backend.run_trends import summarize_architecture_trends

        summary = summarize_architecture_trends(history_directory, args.architecture_id)
    except (ImportError, OSError, TypeError, ValueError) as error:
        print(f"读取架构运行历史失败：{error}", file=sys.stderr)
        return 2

    architectures = summary.get("architectures", [])
    if not architectures:
        if export_path is not None:
            try:
                _export_csv(export_path, [])
            except (OSError, csv.Error) as error:
                print(f"导出架构运行趋势 CSV 失败：{error}", file=sys.stderr)
                return 2
            _print_csv_export(export_path, 0)
        print(f"在 {history_directory} 中未找到架构运行记录。")
        print("请先运行 `python scripts/compare_architectures.py` 保存架构比较结果。")
        return 0

    print(f"架构运行趋势（历史目录：{summary.get('history_root', history_directory)}）")
    for architecture in architectures:
        _print_architecture_trend(architecture)
    if all(not item.get("run_count", 0) for item in architectures):
        print("请先运行 `python scripts/compare_architectures.py` 保存架构比较结果。")
    if export_path is not None:
        try:
            row_count = _export_csv(export_path, architectures)
        except (OSError, csv.Error) as error:
            print(f"导出架构运行趋势 CSV 失败：{error}", file=sys.stderr)
            return 2
        _print_csv_export(export_path, row_count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
