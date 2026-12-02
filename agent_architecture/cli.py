<<<<<<< HEAD
"""Seeded JSON workload generation and concurrency/retry policy comparison."""
=======
"""Validate a handoff envelope or compare two JSON Schema versions."""
>>>>>>> 1d1d539 (Add versioned agent handoff contract validator)

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
<<<<<<< HEAD

from .engine import Graph, Task, Tool, simulate


def workload(data: dict[str, object], seed: int) -> Graph:
    if "tasks" in data:
        tools = tuple(Tool(item["name"], item.get("distribution", "constant"),
                           tuple(item.get("parameters", [1.0])), item.get("concurrency"))
                      for item in data["tools"])
        tasks = tuple(Task(item["name"], item["tool"], tuple(item.get("dependencies", [])))
                      for item in data["tasks"])
        return Graph(tools, tasks)
    count = int(data.get("task_count", 12))
    tool_count = int(data.get("tool_count", 3))
    if count < 1 or tool_count < 1:
        raise ValueError("task_count and tool_count must be positive")
    tools = tuple(Tool(f"tool-{i}", "uniform", (0.5, 2.0)) for i in range(tool_count))
    tasks = []
    if data.get("shape") == "chain":
        for index in range(count):
            dependencies = () if index == 0 else (f"task-{index - 1}",)
            tasks.append(Task(f"task-{index}", tools[index % tool_count].name, dependencies))
    else:
        # One root fans out across a parallel layer, which joins at the final task.
        tasks.append(Task("task-0", tools[0].name))
        if count == 1:
            return Graph(tools, tuple(tasks))
        if count == 2:
            tasks.append(Task("task-1", tools[1 % tool_count].name, ("task-0",)))
        else:
            for index in range(1, count - 1):
                tasks.append(Task(f"task-{index}", tools[index % tool_count].name, ("task-0",)))
            tasks.append(Task(f"task-{count - 1}", tools[(count - 1) % tool_count].name,
                              tuple(f"task-{index}" for index in range(1, count - 1))))
    return Graph(tools, tuple(tasks))
=======
from typing import Any

from .compatibility import compare_schemas
from .validator import validate_envelope


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
>>>>>>> 1d1d539 (Add versioned agent handoff contract validator)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
<<<<<<< HEAD
    parser.add_argument("input", nargs="?", type=Path, help="workload JSON, or generated workload when omitted")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument("--retries", type=int, nargs="+", default=[0])
    parser.add_argument("--retry-probability", type=float, default=0.0)
    parser.add_argument("--deadline", type=float)
    parser.add_argument("--task-count", type=int, default=12)
    parser.add_argument("--tool-count", type=int, default=3)
    parser.add_argument("--shape", choices=("fork_join", "chain"), default="fork_join")
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.input.read_text(encoding="utf-8")) if args.input else {
            "task_count": args.task_count, "tool_count": args.tool_count, "shape": args.shape}
        graph = workload(data, args.seed)
        results = [dict(workers=workers, retry_limit=retries,
                        metrics=simulate(graph, workers, args.seed, retries, args.deadline,
                                         args.retry_probability))
                   for workers in args.workers for retries in args.retries]
        print(json.dumps({"seed": args.seed, "workload": {"tools": len(graph.tools),
                         "tasks": len(graph.tasks)}, "comparisons": results}, sort_keys=True))
        return 0
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
        print(json.dumps({"error": str(error)}, sort_keys=True))
=======
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate_parser = subparsers.add_parser("validate", help="validate an envelope JSON file")
    validate_parser.add_argument("envelope", type=Path)
    compare_parser = subparsers.add_parser("compare", help="compare old and new JSON Schema files")
    compare_parser.add_argument("old_schema", type=Path)
    compare_parser.add_argument("new_schema", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            diagnostics = validate_envelope(read_json(args.envelope))
        else:
            diagnostics = compare_schemas(read_json(args.old_schema), read_json(args.new_schema))
        result = {"ok": not diagnostics, "diagnostics": [item.as_dict() for item in diagnostics]}
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
        return 0 if not diagnostics else 2
    except (OSError, json.JSONDecodeError) as error:
        print(json.dumps({"ok": False, "diagnostics": [{"code": "invalid_input", "path": "$", "message": str(error)}]}, sort_keys=True, separators=(",", ":")))
>>>>>>> 1d1d539 (Add versioned agent handoff contract validator)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
