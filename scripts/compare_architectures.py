#!/usr/bin/env python3
"""用同一份本地文件整理任务运行并比较两个现有架构。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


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
        return (
            super().format_help()
            .replace("usage:", "用法：", 1)
            .replace("options:", "选项：", 1)
            .replace("show this help message and exit", "显示此帮助信息并退出")
        )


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


def _task_prompt(input_directory: Path) -> str:
    paths = "\n".join(
        f"- {path.relative_to(input_directory).as_posix()}"
        for path in _files(input_directory)
    )
    return (
        "按扩展名将这些本地文件归入 markdown、table、text 或 other 分类，"
        "并检查整理结果。输入文件相对路径如下：\n"
        f"{paths}"
    )


def _call_model(
    model: object,
    method_name: str,
    prompt: str,
    model_outputs: list[dict[str, str]],
) -> str:
    call = {"method": method_name, "prompt": prompt}
    model_outputs.append(call)
    try:
        output = getattr(model, method_name)(prompt)
    except Exception as exc:
        call["error_type"] = type(exc).__name__
        raise
    call["output"] = output
    return output


def _run_stategraph(
    input_directory: Path,
    output_directory: Path,
    prompt: str,
) -> dict[str, object]:
    sys.path.insert(0, str(ARCHITECTURES["01-stategraph-agent"]["project"]))
    from src.graph import StateGraph

    tool_calls = 0
    model_outputs: list[dict[str, str]] = []
    graph = StateGraph()

    def organize(state: dict[str, str]) -> dict[str, object]:
        nonlocal tool_calls
        _call_model(graph.model, "generate", prompt, model_outputs)
        tool_calls += 1
        return {
            **state,
            "result": _organize_files(Path(state["input_directory"]), Path(state["output_directory"])),
        }

    graph.add_node("整理文件", organize)
    try:
        result = graph.invoke({
            "input_directory": str(input_directory),
            "output_directory": str(output_directory),
        })
    except Exception as exc:
        events = graph.events
        return {
            "completed": False,
            "tool_calls": tool_calls,
            "model_outputs": model_outputs,
            "execution_steps": sum(event["type"] == "node" for event in events),
            "event_count": len(events),
            "native_events": events,
            "final_output": None,
            "error_type": type(exc).__name__,
        }
    events = result.events
    return {
        "completed": result.status == "completed",
        "tool_calls": tool_calls,
        "model_outputs": model_outputs,
        "execution_steps": result.steps,
        "event_count": len(events),
        "native_events": events,
        "final_output": result.state,
        "error_type": None,
    }


def _run_handoff_runtime(
    input_directory: Path,
    output_directory: Path,
    prompt: str,
) -> dict[str, object]:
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
    model_outputs: list[dict[str, str]] = []
    try:
        _call_model(runtime.model, "respond", prompt, model_outputs)
        results = runtime.run_plan("organizer", [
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
    except Exception as exc:
        events = runtime.log.entries
        return {
            "completed": False,
            "tool_calls": runtime.calls,
            "model_outputs": model_outputs,
            "execution_steps": sum(
                entry["action"] in {"tool_call", "handoff"}
                for entry in events
            ),
            "event_count": len(events),
            "native_events": events,
            "final_output": None,
            "error_type": type(exc).__name__,
        }
    events = runtime.log.entries
    return {
        "completed": True,
        "tool_calls": runtime.calls,
        "model_outputs": model_outputs,
        "execution_steps": sum(
            entry["action"] in {"tool_call", "handoff"}
            for entry in events
        ),
        "event_count": len(events),
        "native_events": events,
        "final_output": results,
        "error_type": None,
    }


def _trace_events(architecture: str, native_events: list[dict[str, object]]) -> list[dict[str, object]]:
    events = []
    for event in native_events:
        if architecture == "01-stategraph-agent":
            kind = str(event["type"])
            node = event.get("node")
            label = f"{kind}: {node}" if node else kind
        else:
            kind = str(event["action"])
            label = " · ".join(
                str(value) for value in (event.get("actor"), kind, event.get("outcome"))
                if value
            )
        events.append({
            "kind": kind,
            "label": label,
            "data": {"native_event": event},
        })
    return events


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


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
    execution = {
        "completed": False,
        "tool_calls": 0,
        "model_outputs": [],
        "execution_steps": 0,
        "event_count": 0,
        "native_events": [],
        "final_output": None,
        "error_type": None,
    }
    error_type = None
    try:
        prompt = _task_prompt(input_snapshot)
        if architecture == "01-stategraph-agent":
            execution = _run_stategraph(input_snapshot, output_directory, prompt)
        else:
            execution = _run_handoff_runtime(input_snapshot, output_directory, prompt)
    except Exception as exc:
        error_type = type(exc).__name__
    if error_type is None:
        error_type = execution["error_type"]
    elapsed_ms = (time.perf_counter_ns() - started_ns) / 1_000_000
    correct, output_manifest = _verify_outputs(input_snapshot, output_directory)
    model_outputs = execution["model_outputs"]
    model_usage = "未调用模型。"
    if model_outputs:
        model_details = "，".join(
            f"{call['method']} 输出：{call['output']}"
            if "output" in call
            else f"{call['method']} 调用失败：{call.get('error_type', '未知错误')}"
            for call in model_outputs
        )
        model_usage = f"调用本地默认模拟模型 {len(model_outputs)} 次，{model_details}"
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
        "model_calls": len(model_outputs),
        "model_usage": model_usage,
        "model_outputs": model_outputs,
        "input_files": input_manifest,
        "output_files": output_manifest,
        "error_type": error_type,
    }
    _write_json(run_directory / "stats.json", stats)
    native_events = execution["native_events"]
    if native_events:
        from shared_sdk.trace import write_trace

        trace_events = _trace_events(architecture, native_events)
        trace_events[-1]["data"].update({
            "final_output": execution["final_output"],
            "output_files": output_manifest,
            "model_outputs": model_outputs,
            "metrics": {
                key: stats[key]
                for key in (
                    "completion_status",
                    "output_correctness",
                    "tool_calls",
                    "execution_steps",
                    "event_count",
                    "elapsed_ms",
                    "model_calls",
                    "model_usage",
                )
            },
        })
        write_trace(run_directory / "trace.json", architecture, trace_events)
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
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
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
        print(f"{label:<20}{str(first_value):<21} {second_value}")
    for architecture in args.architectures:
        artifact_directory = output_directory / architecture / "output"
        if artifact_directory.is_relative_to(ROOT):
            artifact_directory = artifact_directory.relative_to(ROOT)
        print(f"{ARCHITECTURES[architecture]['display_name']}产物目录：{artifact_directory}")
    print(f"两份输入摘要一致：{'是' if input_digests_equal else '否'}")
    print(
        "模型调用："
        f"{first_stats['model_calls']} / {second_stats['model_calls']} "
        "（本地默认模拟模型）；耗时仅供参考，不自动判优。"
    )
    print(f"完整结果：{output_directory}")

    return 0 if input_digests_equal and all(
        stats["completion_status"] == "已完成" and stats["output_correctness"] == "正确"
        for stats in stats_by_architecture.values()
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
