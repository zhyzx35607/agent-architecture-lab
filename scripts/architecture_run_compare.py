#!/usr/bin/env python3
"""比较架构比较历史中的两次运行。"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HISTORY_DIRECTORY = ROOT / "results" / "architecture-comparison"

METRIC_LABELS = {
    "tool_calls": "文件操作调用",
    "execution_steps": "执行步骤",
    "event_count": "事件数",
    "elapsed_ms": "实测耗时（毫秒）",
    "model_calls": "模型调用",
}
RUN_FIELDS = (
    ("run_id", "运行 ID"),
    ("recorded_at_utc", "记录时间（UTC）"),
    ("task", "任务"),
)
RESULT_FIELDS = (
    ("task", "任务"),
    ("started_at_utc", "开始时间（UTC）"),
    ("completion_status", "完成状态"),
    ("output_correctness", "产物正确性"),
)


class ChineseArgumentParser(argparse.ArgumentParser):
    def format_help(self) -> str:
        help_text = super().format_help()
        for english, chinese in (
            ("usage:", "用法："),
            ("positional arguments:", "位置参数："),
            ("options:", "选项："),
            ("optional arguments:", "选项："),
            ("show this help message and exit", "显示此帮助信息并退出"),
        ):
            help_text = help_text.replace(english, chinese, 1)
        return help_text


def _parser() -> argparse.ArgumentParser:
    parser = ChineseArgumentParser(
        description="比较历史目录中两个架构运行的结果和有效指标。",
    )
    parser.add_argument("first_run_id", metavar="第一次运行ID", help="第一次运行的历史 ID")
    parser.add_argument("second_run_id", metavar="第二次运行ID", help="第二次运行的历史 ID")
    parser.add_argument(
        "--history-dir",
        type=Path,
        default=DEFAULT_HISTORY_DIRECTORY,
        metavar="目录",
        help="架构比较历史根目录（默认：results/architecture-comparison）",
    )
    parser.add_argument(
        "--architecture-id",
        metavar="架构ID",
        help="只比较指定架构（默认比较两次运行中出现的所有架构）",
    )
    parser.add_argument(
        "--export-markdown",
        type=Path,
        metavar="文件",
        help="将相同的比较结果导出为 Markdown 文件",
    )
    return parser


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _format_value(value: Any, metric: str | None = None) -> str:
    if value is None:
        return "无效/缺失"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            return "无效值"
        if metric == "elapsed_ms":
            return f"{value:.3f}"
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
    return str(value)


def _metric_label(metric: str) -> str:
    return METRIC_LABELS.get(metric, metric)


def _run_metadata(report: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    return _mapping(report.get(key))


def _print_run(index: int, run: Mapping[str, Any]) -> None:
    print(f"\n第{index}次运行")
    for field, label in RUN_FIELDS:
        value = run.get(field)
        if value is not None:
            print(f"  {label}：{value}")


def _architecture_entries(report: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    comparisons = report.get("comparisons")
    if not isinstance(comparisons, list):
        return []
    return [_mapping(comparison) for comparison in comparisons]


def _print_result_side(label: str, result: Any) -> None:
    result = _mapping(result)
    if not result:
        print(f"  {label}：未找到架构结果。")
        return
    for field, field_label in RESULT_FIELDS:
        if field in result:
            print(f"  {label} {field_label}：{_format_value(result[field])}")


def _print_architecture(architecture: Mapping[str, Any]) -> None:
    architecture_id = str(architecture.get("architecture_id", "未知架构"))
    display_name = architecture.get("display_name") or architecture_id
    first_result = _mapping(architecture.get("first"))
    second_result = _mapping(architecture.get("second"))
    first_metrics = _mapping(first_result.get("metrics"))
    second_metrics = _mapping(second_result.get("metrics"))

    print(f"\n{display_name}（{architecture_id}）")
    _print_result_side("第一次", first_result)
    _print_result_side("第二次", second_result)

    common_metrics = architecture.get("common_metrics", [])
    metric_comparisons = _mapping(architecture.get("metric_comparisons"))
    if common_metrics:
        print("  共有有效指标（差值 = 第二次 − 第一次）：")
        for metric in common_metrics:
            details = _mapping(metric_comparisons.get(metric))
            label = _metric_label(metric)
            print(
                f"    {label}：{_format_value(details.get('first'), metric)} → "
                f"{_format_value(details.get('second'), metric)}；"
                f"差值 {_format_value(details.get('delta'), metric)}"
            )
    else:
        print("  没有两侧均有效的共有指标。")

    first_only = architecture.get("first_only_metrics", [])
    second_only = architecture.get("second_only_metrics", [])
    if first_only or second_only:
        print("  仅一侧有效的指标：")
        for metric in first_only:
            print(
                f"    {_metric_label(metric)}：第一次 "
                f"{_format_value(first_metrics.get(metric), metric)}；第二次无效/缺失"
            )
        for metric in second_only:
            print(
                f"    {_metric_label(metric)}：第一次无效/缺失；第二次 "
                f"{_format_value(second_metrics.get(metric), metric)}"
            )
    else:
        print("  没有仅一侧有效的指标。")


def _markdown_cell(value: Any, metric: str | None = None) -> str:
    text = _format_value(value, metric)
    return text.replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>")


def _markdown_run(index: int, run: Mapping[str, Any]) -> list[str]:
    lines = [f"### 第{index}次运行", "", "| 信息 | 内容 |", "| --- | --- |"]
    for field, label in RUN_FIELDS:
        value = run.get(field)
        if value is not None:
            lines.append(f"| {label} | {_markdown_cell(value)} |")
    return lines


def _markdown_result(label: str, result: Any) -> str:
    result = _mapping(result)
    if not result:
        return f"{label}：未找到架构结果。"
    fields = [
        f"{field_label}：{_markdown_cell(result[field])}"
        for field, field_label in RESULT_FIELDS
        if field in result
    ]
    return f"{label}：" + ("；".join(fields) if fields else "无有效结果字段")


def _markdown_architecture(architecture: Mapping[str, Any]) -> list[str]:
    architecture_id = str(architecture.get("architecture_id", "未知架构"))
    display_name = architecture.get("display_name") or architecture_id
    first_result = _mapping(architecture.get("first"))
    second_result = _mapping(architecture.get("second"))
    first_metrics = _mapping(first_result.get("metrics"))
    second_metrics = _mapping(second_result.get("metrics"))
    common_metrics = architecture.get("common_metrics", [])
    metric_comparisons = _mapping(architecture.get("metric_comparisons"))

    lines = [
        f"### {_markdown_cell(display_name)}（`{_markdown_cell(architecture_id)}`）",
        "",
        _markdown_result("第一次结果", first_result),
        "",
        _markdown_result("第二次结果", second_result),
        "",
        "#### 共有有效指标",
        "",
        "| 指标 | 第一次 | 第二次 | 差值（第二次 − 第一次） |",
        "| --- | ---: | ---: | ---: |",
    ]
    if common_metrics:
        for metric in common_metrics:
            details = _mapping(metric_comparisons.get(metric))
            lines.append(
                f"| {_metric_label(metric)} | {_markdown_cell(details.get('first'), metric)} | "
                f"{_markdown_cell(details.get('second'), metric)} | "
                f"{_markdown_cell(details.get('delta'), metric)} |"
            )
    else:
        lines.append("| 无 | — | — | — |")

    lines.extend([
        "",
        "#### 仅一侧有效的指标",
        "",
        "| 指标 | 第一次 | 第二次 |",
        "| --- | ---: | ---: |",
    ])
    first_only = architecture.get("first_only_metrics", [])
    second_only = architecture.get("second_only_metrics", [])
    if first_only or second_only:
        for metric in first_only:
            lines.append(
                f"| {_metric_label(metric)} | {_markdown_cell(first_metrics.get(metric), metric)} | 无效/缺失 |"
            )
        for metric in second_only:
            lines.append(
                f"| {_metric_label(metric)} | 无效/缺失 | {_markdown_cell(second_metrics.get(metric), metric)} |"
            )
    else:
        lines.append("| 无 | — | — |")
    return lines


def _markdown_report(
    report: Mapping[str, Any],
    architectures: list[Mapping[str, Any]],
) -> str:
    first_run = _run_metadata(report, "first")
    second_run = _run_metadata(report, "second")
    lines = [
        "# 架构运行比较报告",
        "",
        f"- 历史目录：`{_markdown_cell(report.get('history_root', ''))}`",
        "",
        "## 两次运行",
        "",
    ]
    lines.extend(_markdown_run(1, first_run))
    lines.append("")
    lines.extend(_markdown_run(2, second_run))
    lines.extend(["", "## 架构结果", ""])
    if architectures:
        for architecture in architectures:
            lines.extend(_markdown_architecture(architecture))
            lines.append("")
    else:
        lines.append("未找到可比较的架构运行记录。")
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    history_directory = args.history_dir.expanduser().resolve()
    export_path = args.export_markdown.expanduser().resolve() if args.export_markdown else None

    sys.path.insert(0, str(ROOT))
    try:
        from architecture_backend.run_compare import compare_architecture_runs

        report = compare_architecture_runs(
            history_directory,
            args.first_run_id,
            args.second_run_id,
            architecture_id=args.architecture_id,
        )
    except (ImportError, OSError, TypeError, ValueError, KeyError) as error:
        print(f"比较架构运行失败：{error}", file=sys.stderr)
        if isinstance(error, FileNotFoundError):
            print("未找到历史目录或运行记录。", file=sys.stderr)
            return 1
        if isinstance(error, KeyError):
            print("未找到指定运行记录。", file=sys.stderr)
            return 1
        return 2

    if not isinstance(report, Mapping):
        print("比较架构运行失败：后端返回了无效结果。", file=sys.stderr)
        return 2

    first_run = _run_metadata(report, "first")
    second_run = _run_metadata(report, "second")
    print(f"架构运行比较（历史目录：{report.get('history_root', history_directory)}）")
    _print_run(1, first_run)
    _print_run(2, second_run)
    architectures = _architecture_entries(report)
    if architectures:
        for architecture in architectures:
            _print_architecture(architecture)
    else:
        print("\n未找到可比较的架构运行记录。")

    if export_path is not None:
        try:
            export_path.parent.mkdir(parents=True, exist_ok=True)
            export_path.write_text(
                _markdown_report(report, architectures),
                encoding="utf-8",
            )
        except OSError as error:
            print(f"导出 Markdown 比较报告失败：{error}", file=sys.stderr)
            return 2
        print(f"\nMarkdown 报告已导出到：{export_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
