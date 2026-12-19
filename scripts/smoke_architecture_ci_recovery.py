#!/usr/bin/env python3
"""Verify Unicode architecture comparison and Mermaid export through the public CLI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir


ROOT = Path(__file__).resolve().parents[1]
TASK = "验证中文项目中的本地 Python 模块依赖关系。"
PERSONAS = ("architecture_mapper", "code_scout")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _create_project(project: Path) -> None:
    package = project / "src" / "订单服务"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('"""订单服务包。"""\n', encoding="utf-8")
    (package / "入口.py").write_text("from .价格 import 金额\n\n订单金额 = 金额\n", encoding="utf-8")
    (package / "价格.py").write_text("金额 = 42\n", encoding="utf-8")


def _run_cli(project: Path, output_dir: Path, mermaid_path: Path) -> tuple[dict, bytes]:
    command = [
        sys.executable,
        "-X",
        "utf8",
        "-u",
        "-m",
        "agent_architecture_lab.agent_comparison",
        "run",
        "--task",
        TASK,
        "--personas",
        *PERSONAS,
        "--workspace",
        str(project),
        "--timeout",
        "30",
        "--max-tool-calls",
        "10",
        "--output-dir",
        str(output_dir),
        "--mermaid-output",
        str(mermaid_path),
        "--json",
    ]
    environment = {
        key: value for key, value in os.environ.items()
        if key.upper() not in {"OPENAI_API_KEY", "OPENAI_BASE_URL"}
    }
    environment.update({
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    try:
        completed = subprocess.run(
            command,
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("architecture comparison CLI timed out after 60 seconds") from error
    _require(
        completed.returncode == 0,
        f"architecture comparison CLI exited with status {completed.returncode}: "
        f"{completed.stderr.strip() or completed.stdout.strip()}",
    )
    try:
        report = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("architecture comparison CLI did not emit valid UTF-8 JSON") from error
    _require(isinstance(report, dict), "architecture comparison CLI report is not an object")
    _require(mermaid_path.is_file(), f"CLI did not create Mermaid output: {mermaid_path}")
    return report, mermaid_path.read_bytes()


def _module_graph_node_id(graph: str, module_id: str, path: str) -> str:
    suffix = f'["{module_id}<br/>{path}"]'
    matches = [
        line.strip().split("[", 1)[0]
        for line in graph.splitlines()
        if line.strip().endswith(suffix)
    ]
    _require(len(matches) == 1, f"Mermaid graph is missing a unique label for {module_id}")
    return matches[0]


def _verify(project: Path, output_dir: Path, mermaid_path: Path) -> None:
    report, graph_bytes = _run_cli(project, output_dir, mermaid_path)
    agents = report.get("agents")
    _require(isinstance(agents, list), "comparison report omitted agent results")
    _require(
        {agent.get("name") for agent in agents if isinstance(agent, dict)} == set(PERSONAS)
        and all(agent.get("status") == "complete" for agent in agents),
        "both configured personas did not complete successfully",
    )
    _require(report.get("task") == TASK and report.get("workspace") == ".",
             "comparison report did not preserve the task and workspace")

    expected_nodes = {
        "订单服务": "src/订单服务/__init__.py",
        "订单服务.入口": "src/订单服务/入口.py",
        "订单服务.价格": "src/订单服务/价格.py",
    }
    module_map = report.get("module_map")
    _require(isinstance(module_map, dict), "comparison report omitted its module map")
    actual_nodes = {
        node.get("id"): node.get("path")
        for node in module_map.get("nodes", [])
        if isinstance(node, dict)
    }
    _require(actual_nodes == expected_nodes, f"unexpected Unicode module nodes: {actual_nodes}")
    expected_edges = [{
        "source": "订单服务.入口",
        "target": "订单服务.价格",
        "line": 1,
    }]
    _require(module_map.get("edges") == expected_edges,
             f"unexpected local import edges: {module_map.get('edges')}")
    _require(module_map.get("skipped") == [], "module analyzer skipped a Unicode source file")

    json_paths = list(output_dir.glob("*.json"))
    markdown_paths = list(output_dir.glob("*.md"))
    _require(len(json_paths) == len(markdown_paths) == 1,
             "CLI did not write exactly one JSON and Markdown report")
    saved_report = json.loads(json_paths[0].read_text(encoding="utf-8"))
    _require(saved_report == report, "saved JSON report differs from the CLI JSON output")
    markdown = markdown_paths[0].read_text(encoding="utf-8")
    _require("订单服务.入口" in markdown and "订单服务.价格" in markdown,
             "saved Markdown report omitted Unicode module names")

    graph = graph_bytes.decode("utf-8")
    _require(graph.startswith("flowchart TD\n"), "Mermaid output has an unexpected header")
    _require(b"\r" not in graph_bytes, "Mermaid output contains non-normalized CR line endings")
    source = _module_graph_node_id(graph, "订单服务.入口", expected_nodes["订单服务.入口"])
    target = _module_graph_node_id(graph, "订单服务.价格", expected_nodes["订单服务.价格"])
    _require(f"    {source} --> {target}\n" in graph,
             "Mermaid output omitted the directed Chinese-module dependency")
    _require("订单服务".encode("utf-8") in graph_bytes
             and "src/订单服务/入口.py".encode("utf-8") in graph_bytes,
             "Mermaid output bytes do not preserve UTF-8 labels and paths")
    temporary_root = Path(gettempdir()).resolve()
    _require(
        project.resolve().is_relative_to(temporary_root),
        "temporary project escaped the system temporary directory",
    )


def main() -> int:
    with TemporaryDirectory(prefix="architecture-ci-recovery-", dir=gettempdir()) as temporary:
        root = Path(temporary)
        project = root / "中文项目"
        project.mkdir()
        output_dir = root / "比较产物"
        mermaid_path = output_dir / "模块关系图.mmd"
        _create_project(project)
        _verify(project, output_dir, mermaid_path)
    print("Architecture CI recovery smoke passed: real CLI, Unicode module map, and UTF-8 Mermaid export.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Architecture CI recovery smoke failed: {error}", file=sys.stderr)
        raise SystemExit(1)
