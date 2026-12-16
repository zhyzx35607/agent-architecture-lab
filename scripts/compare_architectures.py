#!/usr/bin/env python3
"""用同一份本地文件整理任务运行并比较两个现有架构。"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHITECTURES = {
    "01-stategraph-agent": {
        "display_name": "状态图 Agent",
        "project": ROOT / "01-stategraph-agent",
    },
    "02-agent-handoff-runtime": {
        "display_name": "Agent 交接运行时",
        "project": ROOT / "02-agent-handoff-runtime",
    },
}
TASK_NAME = "local-file-sort"


class ChineseArgumentParser(argparse.ArgumentParser):
    def format_help(self) -> str:
        return super().format_help().replace("usage:", "用法：", 1).replace("options:", "选项：", 1)


def _files(directory: Path) -> list[Path]:
    return sorted(
        (path for path in directory.rglob("*") if path.is_file() and not path.is_symlink()),
        key=lambda path: path.relative_to(directory).as_posix(),
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _category(path: Path) -> str:
    return {
        ".md": "markdown",
        ".txt": "text",
        ".csv": "table",
    }.get(path.suffix.lower(), "other")


def _input_manifest(directory: Path) -> list[dict[str, str]]:
    return [
        {"path": path.relative_to(directory).as_posix(), "sha256": _sha256(path)}
        for path in _files(directory)
    ]


def _organize_files(input_directory: Path, output_directory: Path) -> dict[str, object]:
    organized = []
    for source in _files(input_directory):
        relative_path = source.relative_to(input_directory)
        output_path = output_directory / _category(source) / relative_path
        output_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, output_path)
        organized.append({
            "source": relative_path.as_posix(),
            "category": _category(source),
            "output": output_path.relative_to(output_directory).as_posix(),
        })
    return {"file_count": len(organized), "files": organized}


def _verify_outputs(input_directory: Path, output_directory: Path) -> tuple[bool, list[dict[str, str]]]:
    expected_paths = set()
    matched = True
    input_by_relative_path = {
        path.relative_to(input_directory).as_posix(): path for path in _files(input_directory)
    }
    for relative_path, source in input_by_relative_path.items():
        expected_relative_path = f"{_category(source)}/{relative_path}"
        expected_paths.add(expected_relative_path)
        output_path = output_directory / expected_relative_path
        if not output_path.is_file() or _sha256(source) != _sha256(output_path):
            matched = False

    actual_paths = {
        path.relative_to(output_directory).as_posix()
        for path in _files(output_directory)
    }
    matched = matched and actual_paths == expected_paths
    manifest = [
        {"path": path, "sha256": _sha256(output_directory / path)}
        for path in sorted(actual_paths)
    ]
    return matched, manifest


def _run_stategraph(input_directory: Path, output_directory: Path) -> dict[str, object]:
    sys.path.insert(0, str(ARCHITECTURES["01-stategraph-agent"]["project"]))
    from src.graph import StateGraph

    tool_calls = 0

    def organize(state: dict[str, str]) -> dict[str, object]:
        nonlocal tool_calls
        tool_calls += 1
        return {
            **state,
            "result": _organize_files(Path(state["input_directory"]), Path(state["output_directory"])),
        }

    graph = StateGraph()
    graph.add_node("整理文件", organize)
    result = graph.invoke({
        "input_directory": str(input_directory),
        "output_directory": str(output_directory),
    })
    return {
        "completed": result.status == "completed",
        "tool_calls": tool_calls,
        "execution_steps": result.steps,
        "event_count": len(result.events),
    }


def _run_handoff_runtime(input_directory: Path, output_directory: Path) -> dict[str, object]:
    sys.path.insert(0, str(ARCHITECTURES["02-agent-handoff-runtime"]["project"]))
    from runtime import Agent, Runtime, Tool

    runtime = Runtime(max_calls=3)
    runtime.add_agent(Agent(
        "organizer",
        "整理本地文件",
        allowed_tools=frozenset({"organize_files"}),
        can_handoff_to=frozenset({"reviewer"}),
    ))
    runtime.add_agent(Agent("reviewer", "接收整理结果"))
    runtime.add_tool(Tool(
        "organize_files",
        lambda input_directory, output_directory: _organize_files(
            Path(input_directory), Path(output_directory),
        ),
    ))
    runtime.run_plan("organizer", [
        {
            "kind": "tool",
            "name": "organize_files",
            "args": {
                "input_directory": str(input_directory),
                "output_directory": str(output_directory),
            },
        },
        {"kind": "handoff", "target": "reviewer", "task": "检查文件整理结果"},
    ])
    return {
        "completed": True,
        "tool_calls": runtime.calls,
        "execution_steps": sum(
            entry["action"] in {"tool_call", "handoff"}
            for entry in runtime.log.entries
        ),
        "event_count": len(runtime.log.entries),
    }


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _markdown_cell(value: object) -> str:
    if value is None:
        text = "无"
    elif isinstance(value, bool):
        text = "是" if value else "否"
    elif isinstance(value, list):
        text = "、".join(
            (
                f"{item.get('path', '')}（SHA-256: {item['sha256']}）"
                if isinstance(item, dict) and item.get("sha256")
                else str(item.get("path", ""))
            ) if isinstance(item, dict) else str(item)
            for item in value
        ) or "无"
    else:
        text = str(value)
    return text.replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>")


def _comparison_report(comparison: dict[str, object]) -> str:
    architecture_ids = comparison["architectures"]
    results = comparison["results"]
    first_architecture, second_architecture = architecture_ids
    first_stats = results[first_architecture]
    second_stats = results[second_architecture]
    first_name = first_stats["display_name"]
    second_name = second_stats["display_name"]
    metrics = (
        ("完成状态", "completion_status"),
        ("产物正确性", "output_correctness"),
        ("文件操作调用", "tool_calls"),
        ("执行步骤", "execution_steps"),
        ("事件数", "event_count"),
        ("实测耗时（毫秒）", "elapsed_ms"),
        ("模型调用", "model_calls"),
        ("产物文件", "output_files"),
        ("错误类型", "error_type"),
    )
    lines = [
        "# 架构运行比较报告",
        "",
        f"- 任务：`{_markdown_cell(comparison['task'])}`",
        f"- 生成时间（UTC）：`{_markdown_cell(comparison['recorded_at_utc'])}`",
        f"- 两方案输入摘要一致：{_markdown_cell(comparison['input_digests_equal'])}",
        "",
        "## 参与方案",
        "",
        "| 方案 | 标识 |",
        "| --- | --- |",
        f"| {_markdown_cell(first_name)} | `{_markdown_cell(first_architecture)}` |",
        f"| {_markdown_cell(second_name)} | `{_markdown_cell(second_architecture)}` |",
        "",
        "## 关键结果",
        "",
        f"| 指标 | {_markdown_cell(first_name)} | {_markdown_cell(second_name)} | 差异 |",
        "| --- | --- | --- | --- |",
    ]
    differences = []
    for label, key in metrics:
        first_value = first_stats[key]
        second_value = second_stats[key]
        is_different = first_value != second_value
        if is_different:
            differences.append((label, first_value, second_value))
        first_text = f"{first_value:.3f}" if key == "elapsed_ms" else _markdown_cell(first_value)
        second_text = f"{second_value:.3f}" if key == "elapsed_ms" else _markdown_cell(second_value)
        diff_text = "存在差异" if is_different else "一致"
        lines.append(f"| {label} | {first_text} | {second_text} | {diff_text} |")

    lines.extend(("", "## 差异摘要", ""))
    if differences:
        for label, first_value, second_value in differences:
            first_text = f"{first_value:.3f}" if label == "实测耗时（毫秒）" else _markdown_cell(first_value)
            second_text = f"{second_value:.3f}" if label == "实测耗时（毫秒）" else _markdown_cell(second_value)
            note = "；耗时仅供参考" if label == "实测耗时（毫秒）" else ""
            lines.append(
                f"- **{label}**：{_markdown_cell(first_name)} 为 {first_text}；"
                f"{_markdown_cell(second_name)} 为 {second_text}{note}。"
            )
    else:
        lines.append("- 所列关键指标一致。")

    lines.extend(("", "## 评审说明", "", f"{_markdown_cell(comparison['winner_note'])}", ""))
    return "\n".join(lines)


def _write_comparison_report(output_directory: Path, comparison: dict[str, object]) -> Path:
    report_path = output_directory / "comparison-report.md"
    report_path.write_text(_comparison_report(comparison), encoding="utf-8")
    return report_path


def _run_one(architecture: str, input_directory: Path, run_directory: Path) -> dict[str, object]:
    input_snapshot = run_directory / "input"
    output_directory = run_directory / "output"
    input_snapshot.mkdir(parents=True)
    output_directory.mkdir()
    for source in _files(input_directory):
        relative_path = source.relative_to(input_directory)
        destination = input_snapshot / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)

    input_manifest = _input_manifest(input_snapshot)
    started_at = datetime.now(timezone.utc).isoformat()
    started_ns = time.perf_counter_ns()
    execution = {"completed": False, "tool_calls": 0, "execution_steps": 0, "event_count": 0}
    error_type = None
    try:
        if architecture == "01-stategraph-agent":
            execution = _run_stategraph(input_snapshot, output_directory)
        else:
            execution = _run_handoff_runtime(input_snapshot, output_directory)
    # Persist every per-architecture failure while allowing the comparison to finish.
    except Exception as exc:  # noqa: BLE001
        error_type = type(exc).__name__
    elapsed_ms = (time.perf_counter_ns() - started_ns) / 1_000_000
    correct, output_manifest = _verify_outputs(input_snapshot, output_directory)
    stats = {
        "architecture": architecture,
        "display_name": ARCHITECTURES[architecture]["display_name"],
        "task": TASK_NAME,
        "started_at_utc": started_at,
        "completion_status": "已完成" if execution["completed"] else "失败",
        "output_correctness": "正确" if execution["completed"] and correct else "不正确",
        "tool_calls": execution["tool_calls"],
        "execution_steps": execution["execution_steps"],
        "event_count": execution["event_count"],
        "elapsed_ms": round(elapsed_ms, 3),
        "model_calls": 0,
        "model_usage": "未调用模型；任务仅使用本地确定性代码。",
        "input_files": input_manifest,
        "output_files": output_manifest,
        "error_type": error_type,
    }
    _write_json(run_directory / "stats.json", stats)
    return stats


def _default_output_directory() -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return ROOT / "results" / "architecture-comparison" / stamp


def _parser() -> argparse.ArgumentParser:
    parser = ChineseArgumentParser(
        description="用同一份本地文件整理任务实跑两个现有 Agent 架构，并保存输入、产物和统计。",
    )
    parser.add_argument(
        "--task",
        choices=[TASK_NAME],
        default=TASK_NAME,
        help="共同任务：按扩展名归类并复制本地文件（默认：local-file-sort）",
    )
    parser.add_argument(
        "--architectures",
        nargs=2,
        choices=tuple(ARCHITECTURES),
        default=list(ARCHITECTURES),
        metavar=("方案一", "方案二"),
        help="要比较的两个现有执行入口；必须同时选择状态图和交接运行时",
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=ROOT / "examples" / "architecture_comparison" / "input",
        help="待整理的本地文件目录（默认：仓库内脱敏样例）",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="结果保存目录（默认：results/architecture-comparison 下的新目录）",
    )
    parser.add_argument(
        "--export-report",
        action="store_true",
        help="从 --output-dir 中已有的 comparison.json 重新生成并显示 Markdown 报告",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.export_report:
        if args.output_dir is None:
            parser.error("导出已有报告时必须通过 --output-dir 指定比较结果目录。")
        output_directory = args.output_dir.expanduser().resolve()
        comparison_path = output_directory / "comparison.json"
        if not comparison_path.is_file():
            print(
                f"未找到比较结果：{comparison_path}。请先运行架构比较，再指定该结果目录。",
                file=sys.stderr,
            )
            return 1
        comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
        report_path = _write_comparison_report(output_directory, comparison)
        print(f"已导出 Markdown 报告：{report_path}")
        print(report_path.read_text(encoding="utf-8"))
        return 0

    selected = set(args.architectures)
    if selected != set(ARCHITECTURES):
        parser.error("当前同任务比较要求同时选择两个不同的现有方案。")

    input_directory = args.input_dir.expanduser().resolve()
    if not input_directory.is_dir():
        parser.error(f"输入目录不存在：{input_directory}")
    if not _files(input_directory):
        parser.error("输入目录中没有可整理的普通文件。")

    output_directory = (args.output_dir or _default_output_directory()).expanduser().resolve()
    if (output_directory == input_directory
            or output_directory.is_relative_to(input_directory)
            or input_directory.is_relative_to(output_directory)):
        parser.error("结果目录不能与输入目录重叠。")
    if output_directory.exists() and any(output_directory.iterdir()):
        parser.error(f"结果目录非空；请选用新目录：{output_directory}")
    output_directory.mkdir(parents=True, exist_ok=True)

    stats_by_architecture = {}
    for architecture in args.architectures:
        run_directory = output_directory / architecture
        run_directory.mkdir()
        stats_by_architecture[architecture] = _run_one(
            architecture, input_directory, run_directory,
        )

    input_digests_equal = (
        stats_by_architecture[args.architectures[0]]["input_files"]
        == stats_by_architecture[args.architectures[1]]["input_files"]
    )
    comparison = {
        "task": TASK_NAME,
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "architectures": list(args.architectures),
        "input_digests_equal": input_digests_equal,
        "results": stats_by_architecture,
        "winner": None,
        "winner_note": "不按耗时自动判胜；请结合完成状态、产物正确性和任务需求判断。",
    }
    _write_json(output_directory / "comparison.json", comparison)
    report_path = _write_comparison_report(output_directory, comparison)

    first_architecture, second_architecture = args.architectures
    first_stats = stats_by_architecture[first_architecture]
    second_stats = stats_by_architecture[second_architecture]
    print("同一任务实跑比较：本地文件按扩展名归类")
    print(
        f"指标                 "
        f"{ARCHITECTURES[first_architecture]['display_name']:<20} "
        f"{ARCHITECTURES[second_architecture]['display_name']}"
    )
    rows = (
        ("完成状态", first_stats["completion_status"], second_stats["completion_status"]),
        ("产物正确性", first_stats["output_correctness"], second_stats["output_correctness"]),
        ("文件操作调用", first_stats["tool_calls"], second_stats["tool_calls"]),
        ("执行步骤", first_stats["execution_steps"], second_stats["execution_steps"]),
        ("实测耗时（毫秒）", first_stats["elapsed_ms"], second_stats["elapsed_ms"]),
        (
            "产物清单",
            "、".join(item["path"] for item in first_stats["output_files"]),
            "、".join(item["path"] for item in second_stats["output_files"]),
        ),
    )
    for label, first_value, second_value in rows:
        if label == "实测耗时（毫秒）":
            first_value = f"{first_value:.3f}"
            second_value = f"{second_value:.3f}"
        print(f"{label:<20}{first_value!s:<21} {second_value}")
    for architecture in args.architectures:
        artifact_directory = output_directory / architecture / "output"
        if artifact_directory.is_relative_to(ROOT):
            artifact_directory = artifact_directory.relative_to(ROOT)
        print(f"{ARCHITECTURES[architecture]['display_name']}产物目录：{artifact_directory}")
    print(f"两份输入摘要一致：{'是' if input_digests_equal else '否'}")
    print("模型调用：0（纯本地任务）；耗时仅供参考，不自动判优。")
    print(f"完整结果：{output_directory}")
    print(f"Markdown 报告：{report_path}")

    return 0 if input_digests_equal and all(
        stats["completion_status"] == "已完成" and stats["output_correctness"] == "正确"
        for stats in stats_by_architecture.values()
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
