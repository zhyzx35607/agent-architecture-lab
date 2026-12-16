#!/usr/bin/env python3
"""展示架构方案所有历史运行的评分卡。"""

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
        description="查看仅含历史记录架构方案的评分卡和参考指标。",
    )
    parser.add_argument(
        "architecture_id",
        nargs="?",
        metavar="架构方案ID",
        help="只查看当前历史中有记录的指定方案，省略时查看所有有记录方案",
    )
    parser.add_argument(
        "--history-dir",
        type=Path,
        default=DEFAULT_HISTORY_DIRECTORY,
        metavar="目录",
        help="架构比较历史根目录（默认：results/architecture-comparison）",
    )
    parser.add_argument(
        "--export-markdown",
        type=Path,
        metavar="文件",
        help="将所选方案的评分卡导出为 Markdown 文件",
    )
    return parser


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _format_number(value: Any, metric: str | None = None) -> str:
    if value is None:
        return "无数据"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if not math.isfinite(value):
        return "无数据"
    if metric == "elapsed_ms":
        return f"{value:.3f}"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _format_rate(value: Any) -> str:
    if value is None:
        return "无数据"
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "无效值"
    return f"{value * 100:.1f}%"


def _status(value: Any) -> str:
    if value is True:
        return "达标"
    if value is False:
        return "未达标"
    return "无数据"


def _print_scorecard(scorecard: Mapping[str, Any]) -> None:
    architecture_id = str(scorecard.get("architecture_id", "未知方案"))
    display_name = scorecard.get("display_name") or architecture_id
    criteria = _mapping(scorecard.get("criteria"))
    reference_metrics = _mapping(scorecard.get("reference_metrics"))

    print(f"\n{display_name}（{architecture_id}）")
    print(f"  历史运行次数：{_format_number(scorecard.get('run_count'))}")
    print(f"  总体判定：{_status(scorecard.get('met'))}")
    print("  目标检查：")
    for key in ("completion_rate", "correctness_rate"):
        criterion = _mapping(criteria.get(key))
        if not criterion:
            continue
        label = criterion.get("label", key)
        met_runs = criterion.get("met_runs")
        total_runs = criterion.get("total_runs")
        print(
            f"    {label}：实际 {_format_rate(criterion.get('actual'))}，"
            f"目标 {_format_rate(criterion.get('target'))}，"
            f"{_status(criterion.get('met'))}"
            f"（达标记录 {_format_number(met_runs)} / {_format_number(total_runs)}）"
        )

    unmet_keys = scorecard.get("unmet_criteria")
    if isinstance(unmet_keys, list) and unmet_keys:
        labels = [
            str(_mapping(criteria.get(key)).get("label", key))
            for key in unmet_keys
        ]
        print(f"  未达标项：{'、'.join(labels)}")
    elif scorecard.get("met") is None:
        print("  未达标项：无历史数据")
    else:
        print("  未达标项：无")

    print("  参考指标（仅供参考，不参与判定）：")
    for metric, default_label in METRIC_LABELS.items():
        details = _mapping(reference_metrics.get(metric))
        summary = _mapping(details.get("summary"))
        label = details.get("label", default_label)
        count = _format_number(summary.get("count"))
        average = _format_number(summary.get("average"), metric)
        minimum = _format_number(summary.get("min"), metric)
        maximum = _format_number(summary.get("max"), metric)
        print(
            f"    {label}：有效记录 {count} 条，平均值 {average}，"
            f"最小值 {minimum}，最大值 {maximum}"
        )


def _markdown_cell(value: Any) -> str:
    if value is None:
        return "—"
    return (
        str(value)
        .replace("|", "\\|")
        .replace("`", "\\`")
        .replace("\r\n", "<br>")
        .replace("\n", "<br>")
    )


def _markdown_report(
    scorecards: list[Mapping[str, Any]],
    history_root: str,
    export_architecture_scorecard_markdown: Any,
) -> str:
    if not scorecards:
        return (
            "# 架构运行评分卡\n\n"
            f"- 历史目录：`{_markdown_cell(history_root)}`\n\n"
            "未找到架构运行记录。请先运行 `python scripts/compare_architectures.py` 保存架构比较结果。\n"
        )
    if len(scorecards) == 1:
        return export_architecture_scorecard_markdown(scorecards[0])

    lines = [
        "# 架构运行评分卡汇总",
        "",
        f"- 历史目录：`{_markdown_cell(history_root)}`",
        "",
    ]
    for scorecard in scorecards:
        architecture_id = scorecard.get("architecture_id", "未知方案")
        display_name = scorecard.get("display_name") or architecture_id
        report = export_architecture_scorecard_markdown(scorecard)
        report_lines = report.splitlines()
        if report_lines and report_lines[0].startswith("# "):
            report_lines = report_lines[1:]
        report_lines = [
            f"### {line[3:]}" if line.startswith("## ") else line
            for line in report_lines
        ]
        lines.extend([
            f"## {_markdown_cell(display_name)}（`{_markdown_cell(architecture_id)}`）",
            "",
            *report_lines,
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def _write_markdown(path: Path, contents: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    history_directory = args.history_dir.expanduser().resolve()
    export_path = args.export_markdown.expanduser().resolve() if args.export_markdown else None

    sys.path.insert(0, str(ROOT))
    try:
        from architecture_backend.run_trends import summarize_architecture_trends
        from architecture_backend.scorecard import (
            export_architecture_scorecard_markdown,
            generate_architecture_scorecard,
        )

        if history_directory.exists():
            summary = summarize_architecture_trends(history_directory)
            available_architectures = [
                architecture
                for architecture in summary.get("architectures", [])
                if isinstance(architecture, Mapping) and architecture.get("run_count", 0) > 0
            ]
        else:
            summary = {"history_root": str(history_directory), "architectures": []}
            available_architectures = []
    except (ImportError, OSError, TypeError, ValueError, KeyError) as error:
        print(f"读取架构评分卡历史失败：{error}", file=sys.stderr)
        return 2

    if args.architecture_id is not None:
        matches = [
            architecture
            for architecture in available_architectures
            if architecture.get("architecture_id") == args.architecture_id
        ]
        if not matches:
            available_ids = [
                str(architecture.get("architecture_id"))
                for architecture in available_architectures
            ]
            print(
                f"架构方案 {args.architecture_id!r} 在历史目录中没有运行记录。",
                file=sys.stderr,
            )
            if available_ids:
                print(f"有历史记录的方案：{'、'.join(available_ids)}", file=sys.stderr)
            else:
                print("当前历史目录没有可选的架构方案。", file=sys.stderr)
            return 2
        selected_ids = [args.architecture_id]
    else:
        selected_ids = [
            str(architecture.get("architecture_id"))
            for architecture in available_architectures
            if isinstance(architecture.get("architecture_id"), str)
        ]

    scorecards: list[Mapping[str, Any]] = []
    try:
        for architecture_id in selected_ids:
            scorecard = generate_architecture_scorecard(history_directory, architecture_id)
            if isinstance(scorecard, Mapping):
                scorecards.append(scorecard)
    except (OSError, TypeError, ValueError, KeyError) as error:
        print(f"生成架构运行评分卡失败：{error}", file=sys.stderr)
        return 2

    print(f"架构运行评分卡（历史目录：{summary.get('history_root', history_directory)}）")
    if scorecards:
        for scorecard in scorecards:
            _print_scorecard(scorecard)
    else:
        print("未找到架构运行记录。")
        print("请先运行 `python scripts/compare_architectures.py` 保存架构比较结果。")

    if export_path is not None:
        try:
            contents = _markdown_report(
                scorecards,
                str(summary.get("history_root", history_directory)),
                export_architecture_scorecard_markdown,
            )
            _write_markdown(export_path, contents)
        except (OSError, TypeError, ValueError) as error:
            print(f"导出 Markdown 评分卡失败：{error}", file=sys.stderr)
            return 2
        print(f"\nMarkdown 评分卡已导出到：{export_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
