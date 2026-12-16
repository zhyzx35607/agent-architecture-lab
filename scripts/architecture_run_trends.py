#!/usr/bin/env python3
"""查看本地架构比较记录中的运行趋势。"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import date, datetime, time, timezone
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
RUN_METRIC_LABELS = {
    **METRIC_LABELS,
    "tool_calls": "操作调用",
    "elapsed_ms": "耗时（毫秒）",
}
RUN_METRIC_ORDER = (
    "tool_calls",
    "execution_steps",
    "event_count",
    "model_calls",
    "elapsed_ms",
)
ALLOWED_METRICS = (
    "tool_calls",
    "execution_steps",
    "event_count",
    "model_calls",
    "elapsed_ms",
)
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
IDENTITY_COLUMNS = CSV_COLUMNS[:8]
CSV_METRIC_COLUMNS = CSV_COLUMNS[8:]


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
    parser.add_argument(
        "--from",
        dest="start_time",
        metavar="时间",
        help="仅包含此时刻及之后的记录（ISO 日期或带时区时间）",
    )
    parser.add_argument(
        "--to",
        dest="end_time",
        metavar="时间",
        help="仅包含此时刻及之前的记录（ISO 日期或带时区时间）",
    )
    parser.add_argument(
        "--metrics",
        metavar="指标列表",
        help="逗号分隔的指标名（默认全部）：tool_calls,execution_steps,event_count,model_calls,elapsed_ms",
    )
    return parser


def _parse_cli_time(value: str | None, option: str, *, is_end: bool = False) -> datetime | None:
    if value is None:
        return None

    text = value.strip()
    try:
        parsed_date = date.fromisoformat(text)
    except ValueError:
        try:
            parsed_datetime = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(
                f"{option} 参数格式无效：{value!r}。请使用 ISO 日期（YYYY-MM-DD）"
                "或带时区的 ISO 时间。"
            ) from error
        if parsed_datetime.tzinfo is None:
            raise ValueError(f"{option} 时间必须包含时区，例如 2025-01-02T03:04:05+00:00。")
        return parsed_datetime.astimezone(timezone.utc)

    boundary = time.max if is_end else time.min
    return datetime.combine(parsed_date, boundary, tzinfo=timezone.utc)


def _parse_metrics(value: str | None) -> tuple[str, ...]:
    if value is None:
        return tuple(METRIC_LABELS)

    metrics = [metric.strip() for metric in value.split(",")]
    if not metrics or any(not metric for metric in metrics):
        raise ValueError("--metrics 指标列表不能为空，且指标名之间不能留空。")

    unknown_metrics = [metric for metric in metrics if metric not in ALLOWED_METRICS]
    if unknown_metrics:
        supported = ", ".join(ALLOWED_METRICS)
        unknown = ", ".join(dict.fromkeys(unknown_metrics))
        raise ValueError(f"--metrics 包含未知指标：{unknown}。支持的指标：{supported}。")

    return tuple(dict.fromkeys(metrics))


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


def _print_architecture_trend(
    architecture: dict[str, Any],
    metrics_to_show: tuple[str, ...],
) -> None:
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
    for metric in metrics_to_show:
        label = METRIC_LABELS[metric]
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
    run_metrics = tuple(metric for metric in RUN_METRIC_ORDER if metric in metrics_to_show)
    run_columns = ("时间（UTC）", "任务", "完成状态", "产物正确性") + tuple(
        RUN_METRIC_LABELS[metric] for metric in run_metrics
    )
    print("  " + " | ".join(run_columns))
    for run in architecture.get("runs", []):
        values = (
            run.get("recorded_at_utc") or "—",
            run.get("task") or "—",
            run.get("completion_status") or "—",
            run.get("output_correctness") or "—",
        ) + tuple(
            _format_number(run.get(metric), metric)
            for metric in run_metrics
        )
        print("  " + " | ".join(str(value) for value in values))


def _export_csv(
    path: Path,
    architectures: list[dict[str, Any]],
    metrics_to_export: tuple[str, ...] = CSV_METRIC_COLUMNS,
) -> int:
    row_count = 0
    columns = (*IDENTITY_COLUMNS, *metrics_to_export)
    with path.open("w", encoding="utf-8-sig", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=columns)
        writer.writeheader()
        for architecture in architectures:
            for run in architecture.get("runs", []):
                row = {
                    "architecture_id": architecture["architecture_id"],
                }
                row.update({column: run.get(column) for column in columns[1:]})
                writer.writerow(row)
                row_count += 1
    return row_count


def _print_csv_export(path: Path, row_count: int) -> None:
    print(f"CSV 已导出到：{path}（{row_count} 条运行记录）。")
    if not row_count:
        print("没有可导出的架构运行记录，CSV 仅包含字段标题。")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        start_time = _parse_cli_time(args.start_time, "--from")
        end_time = _parse_cli_time(args.end_time, "--to", is_end=True)
        metrics_to_show = _parse_metrics(args.metrics)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    if start_time is not None and end_time is not None and start_time > end_time:
        print("--from 不能晚于 --to。", file=sys.stderr)
        return 2

    history_directory = args.history_dir.expanduser().resolve()
    export_path = args.export_csv.expanduser().resolve() if args.export_csv else None
    csv_metrics = tuple(metric for metric in CSV_METRIC_COLUMNS if metric in metrics_to_show)
    if not history_directory.exists():
        if export_path is not None:
            try:
                _export_csv(export_path, [], csv_metrics)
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
        from architecture_backend.run_trends import (
            filter_architecture_trends,
            summarize_architecture_trends,
        )

        summary = summarize_architecture_trends(history_directory, args.architecture_id)
        initial_architectures = summary.get("architectures", [])
        initial_run_count = sum(item.get("run_count", 0) for item in initial_architectures)
        summary = filter_architecture_trends(summary, start_time, end_time)
    except (ImportError, OSError, TypeError, ValueError) as error:
        print(f"读取架构运行历史失败：{error}", file=sys.stderr)
        return 2

    architectures = summary.get("architectures", [])
    filtered_run_count = sum(item.get("run_count", 0) for item in architectures)
    if not architectures:
        if export_path is not None:
            try:
                _export_csv(export_path, [], csv_metrics)
            except (OSError, csv.Error) as error:
                print(f"导出架构运行趋势 CSV 失败：{error}", file=sys.stderr)
                return 2
            _print_csv_export(export_path, 0)
        print(f"在 {history_directory} 中未找到架构运行记录。")
        print("请先运行 `python scripts/compare_architectures.py` 保存架构比较结果。")
        return 0

    print(f"架构运行趋势（历史目录：{summary.get('history_root', history_directory)}）")
    if initial_run_count and not filtered_run_count and (start_time is not None or end_time is not None):
        print("指定时间范围内没有匹配的架构运行记录。")
        if export_path is not None:
            try:
                row_count = _export_csv(export_path, architectures, csv_metrics)
            except (OSError, csv.Error) as error:
                print(f"导出架构运行趋势 CSV 失败：{error}", file=sys.stderr)
                return 2
            _print_csv_export(export_path, row_count)
        return 0

    for architecture in architectures:
        _print_architecture_trend(architecture, metrics_to_show)
    if all(not item.get("run_count", 0) for item in architectures):
        print("请先运行 `python scripts/compare_architectures.py` 保存架构比较结果。")
    if export_path is not None:
        try:
            row_count = _export_csv(export_path, architectures, csv_metrics)
        except (OSError, csv.Error) as error:
            print(f"导出架构运行趋势 CSV 失败：{error}", file=sys.stderr)
            return 2
        _print_csv_export(export_path, row_count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
