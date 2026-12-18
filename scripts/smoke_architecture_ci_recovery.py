#!/usr/bin/env python3
"""用同一批离线运行记录验证架构历史、运行比较和评分卡入口。"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
INPUT_DIR = ROOT / "examples" / "architecture_comparison" / "input"
ARCHITECTURES = ("01-stategraph-agent", "02-agent-handoff-runtime")
RUN_IDS = ("run-1", "run-2")
STATUS_FIELDS = {"task": "local-file-sort", "completion_status": "已完成", "output_correctness": "正确"}
METRICS = {
    "tool_calls": "文件操作调用",
    "execution_steps": "执行步骤",
    "event_count": "事件数",
    "elapsed_ms": "实测耗时（毫秒）",
    "model_calls": "模型调用",
}
RUN_METRIC_LABELS = {
    "tool_calls": "操作调用",
    "execution_steps": "执行步骤",
    "event_count": "事件数",
    "model_calls": "模型调用",
    "elapsed_ms": "耗时（毫秒）",
}
RUN_METRIC_ORDER = tuple(RUN_METRIC_LABELS)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _run(script: str, *args: str | Path) -> str:
    command = [sys.executable, "-X", "utf8", str(ROOT / "scripts" / script), *map(str, args)]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8", timeout=120)
    _require(
        result.returncode == 0,
        f"{script} 退出码为 {result.returncode}，参数为 {args!r}\n{result.stdout}{result.stderr}",
    )
    return result.stdout


def _create_history(history: Path) -> dict[tuple[str, str], dict[str, Any]]:
    inputs = [
        {"path": path.relative_to(INPUT_DIR).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        for path in sorted(INPUT_DIR.rglob("*"), key=lambda path: path.as_posix())
        if path.is_file() and not path.is_symlink()
    ]
    _require(bool(inputs), "没有找到离线输入样例")
    records = {}
    for run_id in RUN_IDS:
        run_dir = history / run_id
        _run("compare_architectures.py", "--input-dir", INPUT_DIR, "--output-dir", run_dir)
        comparison = json.loads((run_dir / "comparison.json").read_text(encoding="utf-8"))
        _require(comparison["task"] == STATUS_FIELDS["task"], f"{run_id} 的任务不符")
        _require(set(comparison["architectures"]) == set(ARCHITECTURES), f"{run_id} 的架构不符")
        _require(comparison["input_digests_equal"] is True, f"{run_id} 的输入摘要不一致")
        for architecture in ARCHITECTURES:
            context = f"{run_id}/{architecture}"
            stats = json.loads((run_dir / architecture / "stats.json").read_text(encoding="utf-8"))
            _require(stats == comparison["results"][architecture], f"{context} 的两份统计不一致")
            _require(stats["architecture"] == architecture, f"{context} 的架构标识不符")
            _require(stats["input_files"] == inputs, f"{context} 的输入摘要与离线样例不一致")
            for field, expected in STATUS_FIELDS.items():
                _require(stats.get(field) == expected, f"{context} 的 {field} 应为 {expected}")
            for metric in METRICS:
                value = stats.get(metric)
                valid_types = (int, float) if metric == "elapsed_ms" else (int,)
                _require(
                    type(value) in valid_types and math.isfinite(value) and value >= 0,
                    f"{context} 的 {metric} 无效：{value!r}",
                )
            _require(stats["model_calls"] == 0, f"{context} 发生了模型调用")
            records[architecture, run_id] = {**stats, "recorded_at_utc": comparison["recorded_at_utc"]}
    return records


def _check_trends(history: Path, records: dict[tuple[str, str], dict[str, Any]]) -> None:
    export = history.parent / "trends.csv"
    stdout = _run("architecture_run_trends.py", "--history-dir", history, "--export-csv", export)
    for architecture in ARCHITECTURES:
        display_name = records[architecture, RUN_IDS[-1]]["display_name"]
        architecture_records = [records[architecture, run_id] for run_id in RUN_IDS]
        expected_lines = [
            f"历史记录：{len(RUN_IDS)} 次",
            "完成率：100.0%    产物正确率：100.0%",
            "指标汇总（有效记录数 / 平均值 / 最小值 / 最大值）",
        ]
        for metric, label in METRICS.items():
            values = [record[metric] for record in architecture_records]
            expected_lines.append(
                f"  {label}：{_format_number(len(values), metric)} / "
                f"{_format_number(sum(values) / len(values), metric)} / "
                f"{_format_number(min(values), metric)} / {_format_number(max(values), metric)}"
            )

        expected_lines.extend([
            "按时间记录",
            "  时间（UTC） | 任务 | 完成状态 | 产物正确性 | "
            + " | ".join(RUN_METRIC_LABELS[metric] for metric in RUN_METRIC_ORDER),
        ])
        for record in architecture_records:
            run_values = [
                _format_number(record[metric], metric)
                for metric in RUN_METRIC_ORDER
            ]
            expected_lines.append(
                "  "
                + " | ".join([
                    record["recorded_at_utc"],
                    record["task"],
                    record["completion_status"],
                    record["output_correctness"],
                    *run_values,
                ])
            )
        _check_section(stdout, f"{display_name}（{architecture}）", "\n\n", expected_lines)

    with export.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    by_run = {(row["architecture_id"], row["run_id"]): row for row in rows}
    _require(len(rows) == len(records) and by_run.keys() == records.keys(), "趋势 CSV 的运行记录不符")
    for (architecture, run_id), stats in records.items():
        row = by_run[architecture, run_id]
        context = f"趋势 CSV 中 {run_id}/{architecture}"
        _require(row.get("comparison_file") == f"{run_id}/comparison.json", f"{context} 的记录路径不符")
        for field in ("recorded_at_utc", "started_at_utc", *STATUS_FIELDS):
            _require(bool(stats[field]) and row.get(field) == stats[field], f"{context} 的 {field} 不符")
        for metric in METRICS:
            _require(float(row[metric]) == stats[metric], f"{context} 的 {metric} 不符")


def _check_section(report: str, heading: str, boundary: str, expected_lines: list[str]) -> None:
    section = report.partition(f"\n{heading}\n")[2].partition(boundary)[0]
    lines = [line.strip() for line in section.splitlines()]
    position = 0
    for line in expected_lines:
        expected = line.strip()
        try:
            position = lines.index(expected, position) + 1
        except ValueError as error:
            raise RuntimeError(f"{heading} 缺少预期内容或顺序不符：{expected}") from error


def _format_number(value: int | float, metric: str) -> str:
    if metric == "elapsed_ms":
        return f"{value:.3f}"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _check_run_compare(history: Path, records: dict[tuple[str, str], dict[str, Any]]) -> None:
    export = history.parent / "run-compare.md"
    stdout = _run(
        "architecture_run_compare.py", *RUN_IDS, "--history-dir", history, "--export-markdown", export,
    )
    markdown = export.read_text(encoding="utf-8")
    for index, run_id in enumerate(RUN_IDS, 1):
        heading = f"第{index}次运行"
        _check_section(stdout, heading, "\n\n", [f"运行 ID：{run_id}"])
        _check_section(markdown, f"### {heading}", "\n### ", [f"| 运行 ID | {run_id} |"])

    for architecture in ARCHITECTURES:
        first, second = (records[architecture, run_id] for run_id in RUN_IDS)
        display_name = first["display_name"]
        stdout_lines = []
        markdown_lines = []
        for phase, stats in (("第一次", first), ("第二次", second)):
            status, correctness = stats["completion_status"], stats["output_correctness"]
            stdout_lines.extend([f"{phase} 完成状态：{status}", f"{phase} 产物正确性：{correctness}"])
            markdown_lines.append(
                f"{phase}结果：任务：{stats['task']}；开始时间（UTC）：{stats['started_at_utc']}；"
                f"完成状态：{status}；产物正确性：{correctness}",
            )
        for metric, label in METRICS.items():
            values = (first[metric], second[metric], second[metric] - first[metric])
            before, after, delta = (f"{value:.3f}" if metric == "elapsed_ms" else str(value) for value in values)
            stdout_lines.append(f"{label}：{before} → {after}；差值 {delta}")
            markdown_lines.append(f"| {label} | {before} | {after} | {delta} |")
        _check_section(stdout, f"{display_name}（{architecture}）", "\n\n", stdout_lines)
        _check_section(markdown, f"### {display_name}（`{architecture}`）", "\n### ", markdown_lines)


def _check_scorecard(history: Path, records: dict[tuple[str, str], dict[str, Any]]) -> None:
    export = history.parent / "scorecard.md"
    stdout = _run("architecture_run_scorecard.py", "--history-dir", history, "--export-markdown", export)
    markdown = export.read_text(encoding="utf-8")
    count = len(RUN_IDS)
    stdout_lines = [
        f"历史运行次数：{count}",
        "总体判定：达标",
    ]
    markdown_lines = [
        f"- 历史记录数：{count}",
        "- 判定：达标",
    ]
    for label in ("完成率", "产物正确率"):
        stdout_lines.append(f"{label}：实际 100.0%，目标 100.0%，达标（达标记录 {count} / {count}）")
        markdown_lines.append(f"| {label} | 100.0% | 100.0% | 达标 | {count} / {count} |")
    markdown_lines.append(
        "目标率以全部历史运行记录为分母，缺失状态按未达标计入。无运行记录时实际值与判定为无数据。"
    )

    for architecture in ARCHITECTURES:
        display_name = records[architecture, RUN_IDS[-1]]["display_name"]
        architecture_stdout_lines = list(stdout_lines)
        architecture_markdown_lines = list(markdown_lines)
        architecture_stdout_lines.append("参考指标（仅供参考，不参与判定）：")
        for metric, label in METRICS.items():
            values = [records[architecture, run_id][metric] for run_id in RUN_IDS]
            average = sum(values) / len(values)
            formatted_average = _format_number(average, metric)
            formatted_minimum = _format_number(min(values), metric)
            formatted_maximum = _format_number(max(values), metric)
            architecture_stdout_lines.append(
                f"{label}：有效记录 {count} 条，平均值 {formatted_average}，"
                f"最小值 {formatted_minimum}，最大值 {formatted_maximum}"
            )
            architecture_markdown_lines.append(
                f"| {label} | {count} | {formatted_average} | {formatted_minimum} | "
                f"{formatted_maximum} | 仅供参考 | 不参与判定 |"
            )

        _check_section(
            stdout,
            f"{display_name}（{architecture}）",
            "\n\n",
            architecture_stdout_lines,
        )
        _check_section(
            markdown,
            f"## {display_name}（`{architecture}`）",
            "\n## ",
            architecture_markdown_lines,
        )


def main() -> None:
    with TemporaryDirectory(prefix="architecture-ci-recovery-") as temporary:
        history = Path(temporary) / "history"
        records = _create_history(history)
        _check_trends(history, records)
        _check_run_compare(history, records)
        _check_scorecard(history, records)
    print("架构集成冒烟检查通过：两次离线运行均成功，趋势报告和 CSV、运行比较及评分卡均已核对。")


if __name__ == "__main__":
    main()
