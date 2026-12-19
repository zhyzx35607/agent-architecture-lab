#!/usr/bin/env python3
"""Verify Unicode architecture comparison and Mermaid export through the public CLI."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TASK = "验证中文项目中的本地 Python 模块依赖关系。"
PERSONAS = ("architecture_mapper", "code_scout")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _check(results: list[dict], name: str, condition: bool, message: str) -> None:
    results.append({"name": name, "passed": bool(condition)})
    _require(condition, message)


def _prepare_output_root(requested_path: str | None) -> Path:
    if requested_path is None:
        return Path(tempfile.mkdtemp(
            prefix="architecture-ci-recovery-",
            dir=tempfile.gettempdir(),
        )).resolve()

    output_root = Path(requested_path).expanduser().resolve()
    if output_root.exists():
        _require(output_root.is_dir(), f"output path is not a directory: {output_root}")
        _require(not any(output_root.iterdir()),
                 f"output directory must be empty to avoid overwriting files: {output_root}")
    else:
        output_root.mkdir(parents=True)
    return output_root


def _write_text(path: Path, content: str | bytes | None) -> None:
    if content is None:
        text = ""
    elif isinstance(content, bytes):
        text = content.decode("utf-8", errors="replace")
    else:
        text = content
    path.write_text(text, encoding="utf-8")


def _repository_changes() -> dict:
    command = ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"]
    scope = {
        "repository_files": None,
        "repository_files_basis": "uncommitted paths at smoke start, not committed or pull-request changes",
        "repository_status_command": command,
    }
    try:
        completed = subprocess.run(
            command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
            timeout=10, check=True,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        scope["repository_status_error"] = str(error)
    else:
        scope["repository_files"] = sorted(
            entry[3:] for entry in completed.stdout.split("\0") if entry
        )
    return scope


def _create_project(project: Path) -> None:
    package = project / "src" / "订单服务"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('"""订单服务包。"""\n', encoding="utf-8")
    (package / "入口.py").write_text("from .价格 import 金额\n\n订单金额 = 金额\n", encoding="utf-8")
    (package / "价格.py").write_text("金额 = 42\n", encoding="utf-8")


def _run_cli(
    project: Path,
    output_dir: Path,
    mermaid_path: Path,
    output_root: Path,
    checks: list[dict],
) -> tuple[dict, bytes]:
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
    (output_root / "cli.command.json").write_text(
        json.dumps(
            {
                "argv": command,
                "cwd": str(ROOT),
                "timeout_seconds": 60,
                "environment_overrides": {
                    "PYTHONUTF8": "1",
                    "PYTHONIOENCODING": "utf-8",
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
                "removed_environment_keys": ["OPENAI_API_KEY", "OPENAI_BASE_URL"],
            },
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    stdout_path = output_root / "cli.stdout.txt"
    stderr_path = output_root / "cli.stderr.txt"
    _write_text(stdout_path, "")
    _write_text(stderr_path, "")
    try:
        completed = subprocess.run(
            command,
            cwd=ROOT,
            env=environment,
            capture_output=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        _write_text(stdout_path, error.stdout)
        _write_text(stderr_path, error.stderr)
        raise RuntimeError("architecture comparison CLI timed out after 60 seconds") from error
    _write_text(stdout_path, completed.stdout)
    _write_text(stderr_path, completed.stderr)
    stdout = completed.stdout.decode("utf-8")
    stderr = completed.stderr.decode("utf-8")
    _check(
        checks,
        "cli_exit_status",
        completed.returncode == 0,
        f"architecture comparison CLI exited with status {completed.returncode}: "
        f"{stderr.strip() or stdout.strip()}",
    )
    try:
        report = json.loads(stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("architecture comparison CLI did not emit valid UTF-8 JSON") from error
    _check(checks, "cli_json_report_is_object", isinstance(report, dict),
           "architecture comparison CLI report is not an object")
    _check(checks, "mermaid_export_created", mermaid_path.is_file(),
           f"CLI did not create Mermaid output: {mermaid_path}")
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


def _verify(
    project: Path,
    output_dir: Path,
    mermaid_path: Path,
    output_root: Path,
    checks: list[dict],
) -> None:
    report, graph_bytes = _run_cli(project, output_dir, mermaid_path, output_root, checks)
    agents = report.get("agents")
    _check(checks, "agent_results_present", isinstance(agents, list),
           "comparison report omitted agent results")
    _check(
        checks,
        "configured_personas_completed",
        {agent.get("name") for agent in agents if isinstance(agent, dict)} == set(PERSONAS)
        and all(isinstance(agent, dict) and agent.get("status") == "complete" for agent in agents),
        "both configured personas did not complete successfully",
    )
    _check(
        checks,
        "task_and_workspace_preserved",
        report.get("task") == TASK and report.get("workspace") == ".",
        "comparison report did not preserve the task and workspace",
    )

    expected_nodes = {
        "订单服务": "src/订单服务/__init__.py",
        "订单服务.入口": "src/订单服务/入口.py",
        "订单服务.价格": "src/订单服务/价格.py",
    }
    module_map = report.get("module_map")
    _check(checks, "module_map_present", isinstance(module_map, dict),
           "comparison report omitted its module map")
    actual_nodes = {
        node.get("id"): node.get("path")
        for node in module_map.get("nodes", [])
        if isinstance(node, dict)
    }
    _check(checks, "unicode_module_nodes", actual_nodes == expected_nodes,
           f"unexpected Unicode module nodes: {actual_nodes}")
    expected_edges = [{
        "source": "订单服务.入口",
        "target": "订单服务.价格",
        "line": 1,
    }]
    _check(checks, "local_import_edge", module_map.get("edges") == expected_edges,
           f"unexpected local import edges: {module_map.get('edges')}")
    _check(checks, "no_unicode_source_skipped", module_map.get("skipped") == [],
           "module analyzer skipped a Unicode source file")

    json_paths = list(output_dir.glob("*.json"))
    markdown_paths = list(output_dir.glob("*.md"))
    _check(checks, "one_json_and_markdown_report",
           len(json_paths) == len(markdown_paths) == 1,
           "CLI did not write exactly one JSON and Markdown report")
    saved_report = json.loads(json_paths[0].read_text(encoding="utf-8"))
    _check(checks, "saved_json_matches_stdout", saved_report == report,
           "saved JSON report differs from the CLI JSON output")
    markdown = markdown_paths[0].read_text(encoding="utf-8")
    _check(checks, "markdown_contains_unicode_modules",
           "订单服务.入口" in markdown and "订单服务.价格" in markdown,
           "saved Markdown report omitted Unicode module names")

    graph = graph_bytes.decode("utf-8")
    _check(checks, "mermaid_header", graph.startswith("flowchart TD\n"),
           "Mermaid output has an unexpected header")
    _check(checks, "mermaid_normalized_line_endings", b"\r" not in graph_bytes,
           "Mermaid output contains non-normalized CR line endings")
    source = _module_graph_node_id(graph, "订单服务.入口", expected_nodes["订单服务.入口"])
    target = _module_graph_node_id(graph, "订单服务.价格", expected_nodes["订单服务.价格"])
    _check(checks, "mermaid_dependency_edge", f"    {source} --> {target}\n" in graph,
           "Mermaid output omitted the directed Chinese-module dependency")
    _check(
        checks,
        "mermaid_utf8_labels_and_paths",
        "订单服务".encode("utf-8") in graph_bytes
        and "src/订单服务/入口.py".encode("utf-8") in graph_bytes,
        "Mermaid output bytes do not preserve UTF-8 labels and paths",
    )
    _check(
        checks,
        "fixture_retained_under_output_root",
        project.resolve().is_relative_to(output_root.resolve()),
        "fixture project escaped the retained output directory",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        help="retain smoke inputs, CLI output, reports, and exports in this empty directory",
    )
    arguments = parser.parse_args()
    try:
        output_root = _prepare_output_root(arguments.output_dir)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Architecture CI recovery smoke failed: {error}", file=sys.stderr)
        return 1

    project = output_root / "中文项目"
    report_dir = output_root / "比较产物"
    mermaid_path = output_root / "exports" / "模块关系图.mmd"
    checks: list[dict] = []
    summary = {
        "status": "running",
        "output_dir": str(output_root),
        "verification_results": checks,
        "diff_scope": {
            **_repository_changes(),
            "runtime_artifact_root": str(output_root),
        },
    }
    failure = None
    try:
        project.mkdir()
        report_dir.mkdir()
        (output_root / "exports").mkdir()
        _create_project(project)
        _verify(project, report_dir, mermaid_path, output_root, checks)
        summary["status"] = "passed"
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        failure = str(error)
        summary["status"] = "failed"
        summary["failure"] = failure
    finally:
        summary["diff_scope"]["runtime_artifacts"] = sorted(
            str(path.relative_to(output_root))
            for path in output_root.rglob("*")
            if path.is_file() and path.name != "summary.json"
        ) + ["summary.json"]
        (output_root / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    if failure is not None:
        print(f"Architecture CI recovery smoke failed: {failure}", file=sys.stderr)
        print(f"Retained artifacts: {output_root}", file=sys.stderr)
        return 1
    print("Architecture CI recovery smoke passed: real CLI, Unicode module map, and UTF-8 Mermaid export.")
    print(f"Retained artifacts: {output_root}")
    print(f"Audit summary: {output_root / 'summary.json'}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Architecture CI recovery smoke failed: {error}", file=sys.stderr)
        raise SystemExit(1)
