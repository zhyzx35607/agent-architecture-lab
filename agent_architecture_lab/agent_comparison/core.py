"""Comparison orchestration for configured, local agent adapters."""

import concurrent.futures
import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

from agent_architecture_lab.module_map import analyze_modules

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PERSONA_DIR = Path(__file__).with_name("personas")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_IGNORED = {".git", ".venv", ".verify-temp", "__pycache__", "node_modules", ".pytest_cache",
            "comparison-runs", "comparisons"}
_MAX_FILE_BYTES = 256 * 1024


def _workspace_files(root, pattern):
    for directory, child_directories, filenames in os.walk(root):
        parent = Path(directory)
        child_directories[:] = sorted(
            name for name in child_directories
            if name not in _IGNORED and not (parent / name).is_symlink()
        )
        for name in sorted(filenames):
            path = parent / name
            if (fnmatch.fnmatchcase(path.relative_to(root).as_posix(), pattern)
                    and not path.is_symlink() and path.is_file()):
                yield path


def load_personas(directory=None):
    """Load the available persona command configurations."""
    directory = Path(directory or DEFAULT_PERSONA_DIR)
    personas = []
    names = set()
    for path in sorted(directory.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        name = data.get("name") if isinstance(data, dict) else None
        description = data.get("description") if isinstance(data, dict) else None
        command = data.get("command") if isinstance(data, dict) else None
        if (not isinstance(name, str) or not _NAME.fullmatch(name)
                or not isinstance(description, str) or not description.strip()
                or not isinstance(command, list) or not command
                or any(not isinstance(part, str) or not part for part in command)):
            raise ValueError(f"Invalid persona configuration: {path.name}")
        if name in names:
            raise ValueError(f"Duplicate persona name: {name}")
        names.add(name)
        personas.append({**data, "name": name, "description": description, "command": command})
    return personas


def _event(events, kind, label, data=None):
    events.append({"sequence": len(events) + 1, "kind": kind, "label": label, "data": data or {}})


def _tool_result(root, name, arguments):
    if name == "list_files":
        pattern = arguments.get("pattern", "*")
        limit = arguments.get("limit", 40)
        if not isinstance(pattern, str) or len(pattern) > 160:
            raise ValueError("pattern must be a short string")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        files = []
        for path in _workspace_files(root, pattern):
            resolved = path.resolve()
            if resolved.is_relative_to(root):
                files.append(resolved.relative_to(root).as_posix())
                if len(files) >= limit:
                    break
        return files
    if name == "search_text":
        query = arguments.get("query")
        pattern = arguments.get("pattern", "*")
        limit = arguments.get("limit", 20)
        if not isinstance(query, str) or not query or len(query) > 400:
            raise ValueError("query must contain 1 to 400 characters")
        if not isinstance(pattern, str) or len(pattern) > 160:
            raise ValueError("pattern must be a short string")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        matches = []
        for path in _workspace_files(root, pattern):
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                continue
            try:
                if resolved.stat().st_size > _MAX_FILE_BYTES:
                    continue
                text = resolved.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            for line_number, line in enumerate(text.splitlines(), 1):
                if query.casefold() in line.casefold():
                    matches.append({"path": resolved.relative_to(root).as_posix(),
                                    "line": line_number, "text": line[:500]})
                    if len(matches) >= limit:
                        return matches
        return matches
    if name == "read_file":
        relative = arguments.get("path")
        if not isinstance(relative, str) or not relative or len(relative) > 500:
            raise ValueError("path must be a relative file path")
        candidate = (root / relative).resolve(strict=True)
        if not candidate.is_relative_to(root) or not candidate.is_file():
            raise ValueError("path must name a repository file")
        if candidate.stat().st_size > _MAX_FILE_BYTES:
            raise ValueError("file exceeds the 256 KiB read limit")
        return candidate.read_text(encoding="utf-8")
    raise ValueError(f"Unknown tool: {name}")


def _invoke(persona, root, request, deadline):
    command = [part.replace("{python}", sys.executable).replace("{root}", str(ROOT))
               for part in persona["command"]]
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(command, 0)
    process = subprocess.run(
        command,
        input=json.dumps(request, ensure_ascii=False, allow_nan=False),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        cwd=root,
        timeout=remaining,
        env={**os.environ, "PYTHONUTF8": "1"},
        check=False,
    )
    if process.returncode:
        detail = process.stderr.strip()[-1000:] or f"adapter exited with status {process.returncode}"
        raise RuntimeError(detail)
    try:
        response = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("adapter must write one JSON object to stdout") from exc
    if not isinstance(response, dict):
        raise ValueError("adapter response must be a JSON object")
    return response


def _artifact_name(value):
    if not isinstance(value, str) or not _NAME.fullmatch(value) or "." not in value:
        raise ValueError("artifact names must be simple filenames with an extension")
    return value


def _run_persona(persona, task, context, root, timeout, max_tool_calls, artifact_dir):
    started = time.monotonic()
    deadline = started + timeout
    events = []
    result = {
        "name": persona["name"],
        "description": persona["description"],
        "status": "complete",
        "answer": "",
        "elapsed_seconds": 0.0,
        "events": events,
        "trace": {"version": 1, "persona": persona["name"], "events": events},
        "artifacts": [],
        "annotations": "",
        "error": None,
    }
    try:
        _event(events, "adapter", "Plan requested", {"phase": "plan"})
        response = _invoke(persona, root, {
            "phase": "plan", "task": task, "context": context or "",
            "tools": ["list_files", "search_text", "read_file"],
        }, deadline)
        calls = response.get("tool_calls", [])
        if not isinstance(calls, list):
            raise ValueError("tool_calls must be a list")
        if len(calls) > max_tool_calls:
            calls = calls[:max_tool_calls]
            _event(events, "limit", "Tool-call limit reached", {"limit": max_tool_calls})
        tool_results = []
        for call in calls:
            name = call.get("name", call.get("tool")) if isinstance(call, dict) else None
            arguments = call.get("arguments", {}) if isinstance(call, dict) else None
            if not isinstance(name, str) or not isinstance(arguments, dict):
                tool_result = {"error": "Each tool call requires a name and arguments object"}
                label = "Invalid tool call"
            else:
                try:
                    tool_result = _tool_result(root, name, arguments)
                    label = f"{name} completed"
                except (OSError, ValueError, RuntimeError) as exc:
                    tool_result = {"error": str(exc)}
                    label = f"{name} failed"
            tool_results.append({"name": name, "arguments": arguments, "result": tool_result})
            _event(events, "tool_call", label,
                   {"name": name, "arguments": arguments, "result": tool_result})
        if isinstance(response.get("answer"), str):
            final = response
        else:
            _event(events, "adapter", "Answer requested", {"phase": "answer"})
            final = _invoke(persona, root, {
                "phase": "answer", "task": task, "context": context or "",
                "tool_results": tool_results,
            }, deadline)
        answer = final.get("answer")
        if not isinstance(answer, str):
            raise ValueError("adapter final response must include a string answer")
        result["answer"] = answer
        artifacts = final.get("artifacts", [])
        if not isinstance(artifacts, list):
            raise ValueError("artifacts must be a list")
        for artifact in artifacts:
            if not isinstance(artifact, dict) or not isinstance(artifact.get("content"), str):
                raise ValueError("each artifact requires a name and string content")
            name = _artifact_name(artifact.get("name"))
            content = artifact["content"]
            if len(content.encode("utf-8")) > _MAX_FILE_BYTES:
                raise ValueError(f"artifact exceeds 256 KiB: {name}")
            artifact_dir.mkdir(parents=True, exist_ok=True)
            destination = artifact_dir / name
            destination.write_text(content, encoding="utf-8")
            result["artifacts"].append({
                "name": name,
                "path": f"{artifact_dir.parent.name}/{artifact_dir.name}/{name}",
                "content": content,
            })
            _event(events, "artifact", f"Created {name}", {"name": name})
        _event(events, "answer", "Final answer ready", {"characters": len(answer)})
    except subprocess.TimeoutExpired:
        result["status"] = "timeout"
        result["error"] = f"Timed out after {timeout:g} seconds"
        _event(events, "error", "Adapter timed out", {"limit_seconds": timeout})
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        result["status"] = "error"
        result["error"] = str(exc)[:1000]
        _event(events, "error", "Adapter failed", {"message": result["error"]})
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return result


def run_comparison(task, persona_names, context=None, timeout=30, max_tool_calls=10,
                   workspace=None, output_dir=None):
    """Run configured agents concurrently on the same task and shared context."""
    if not isinstance(task, str) or not task.strip():
        raise ValueError("task is required")
    if not isinstance(persona_names, (list, tuple)) or len(persona_names) < 2:
        raise ValueError("select at least two personas")
    if any(not isinstance(name, str) for name in persona_names):
        raise ValueError("persona selections must be names")
    if len(set(persona_names)) != len(persona_names):
        raise ValueError("persona selections must be unique")
    if (not isinstance(timeout, (int, float)) or isinstance(timeout, bool)
            or not 0 < timeout <= 300):
        raise ValueError("timeout must be between 0 and 300 seconds")
    if type(max_tool_calls) is not int or max_tool_calls < 1:
        raise ValueError("max_tool_calls must be a positive integer")
    personas = {persona["name"]: persona for persona in load_personas()}
    unknown = [name for name in persona_names if name not in personas]
    if unknown:
        raise ValueError(f"unknown persona: {', '.join(unknown)}")
    root = Path(workspace or ROOT).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("workspace must be a directory")
    if context is not None and not isinstance(context, str):
        raise ValueError("context must be a string")
    identifier = uuid.uuid4().hex[:12]
    output_root = Path(output_dir or ROOT / "comparison-runs").resolve()
    artifact_root = output_root / identifier
    selected = [personas[name] for name in persona_names]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(selected)) as pool:
        futures = [pool.submit(_run_persona, persona, task, context or "", root, timeout,
                               max_tool_calls, artifact_root / persona["name"])
                   for persona in selected]
        agents = [future.result() for future in futures]
    return {
        "version": 1,
        "id": identifier,
        "task": task,
        "context": context or "",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "workspace": ".",
        "limits": {"timeout_seconds": timeout, "max_tool_calls_per_agent": max_tool_calls},
        "winner_note": "",
        "agents": agents,
        "module_map": analyze_modules(root),
    }


def _mermaid_text(value):
    """Escape a label value for a quoted Mermaid node label."""
    return (" ".join(value.splitlines()).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))


def _mermaid_group_id(prefix, used_ids):
    """Return a stable Mermaid subgraph ID for a module prefix."""
    slug = re.sub(r"[^A-Za-z0-9_]", "_", prefix)
    if not slug:
        slug = "root"
    if slug[0].isdigit():
        slug = f"_{slug}"
    base = f"module_group_{slug}"
    group_id = base
    suffix = 2
    while group_id in used_ids:
        group_id = f"{base}_{suffix}"
        suffix += 1
    used_ids.add(group_id)
    return group_id


def _mermaid_group_prefix(module_id):
    """Extract a displayable top-level package prefix from a module ID."""
    prefix = module_id.split(".", 1)[0]
    return prefix or "root"


def export_mermaid(report_or_module_map):
    """Render a report's local module map as a Mermaid flowchart."""
    if not isinstance(report_or_module_map, dict):
        raise ValueError("Expected a comparison report or module map")

    if "module_map" in report_or_module_map:
        module_map = report_or_module_map["module_map"]
        if module_map is None:
            module_map = {}
    elif any(key in report_or_module_map for key in ("nodes", "edges", "skipped")):
        module_map = report_or_module_map
    else:
        module_map = {}

    if not isinstance(module_map, dict):
        raise ValueError("module_map must be an object")

    nodes = module_map.get("nodes", [])
    edges = module_map.get("edges", [])
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ValueError("module_map nodes and edges must be lists")

    normalized_nodes = []
    identifiers = set()
    for node in nodes:
        if (not isinstance(node, dict) or not isinstance(node.get("id"), str)
                or not isinstance(node.get("path"), str)):
            raise ValueError("each module node must have string id and path fields")
        module_id = node["id"]
        if module_id in identifiers:
            raise ValueError(f"duplicate module id: {module_id}")
        identifiers.add(module_id)
        normalized_nodes.append((module_id, node["path"]))
    normalized_nodes.sort(key=lambda node: (node[0], node[1]))
    node_ids = {
        module_id: f"module_{index}"
        for index, (module_id, _) in enumerate(normalized_nodes)
    }

    normalized_edges = []
    for edge in edges:
        if (not isinstance(edge, dict) or not isinstance(edge.get("source"), str)
                or not isinstance(edge.get("target"), str)):
            raise ValueError("each module edge must have string source and target fields")
        source = edge["source"]
        target = edge["target"]
        line = edge.get("line", -1)
        if type(line) is not int:
            raise ValueError("module edge line must be an integer")
        if source not in node_ids or target not in node_ids:
            raise ValueError(f"module edge references an unknown node: {source} -> {target}")
        normalized_edges.append((source, target, line))
    normalized_edges.sort()

    lines = ["flowchart TD"]
    if not normalized_nodes:
        lines.append("    %% 未发现可绘制的 Python 模块依赖关系")
        return "\n".join(lines) + "\n"

    grouped_nodes = {}
    for module_id, path in normalized_nodes:
        prefix = _mermaid_group_prefix(module_id)
        grouped_nodes.setdefault(prefix, []).append((module_id, path))

    group_ids = set()
    for prefix in sorted(grouped_nodes):
        lines.append(
            f'    subgraph {_mermaid_group_id(prefix, group_ids)}["{_mermaid_text(prefix)}"]'
        )
        lines.extend(
            f'        {node_ids[module_id]}["{_mermaid_text(module_id)}<br/>{_mermaid_text(path)}"]'
            for module_id, path in grouped_nodes[prefix]
        )
        lines.append("    end")
    lines.extend(f"    {node_ids[source]} --> {node_ids[target]}"
                 for source, target, _ in normalized_edges)
    return "\n".join(lines) + "\n"


def export_markdown(report):
    """Render a comparison report as portable Markdown."""
    lines = ["# Agent comparison", "", f"Comparison ID: `{report['id']}`", "",
             "## Shared task", "", report["task"], ""]
    module_map = report.get("module_map")
    if isinstance(module_map, dict):
        nodes = module_map.get("nodes", [])
        edges = module_map.get("edges", [])
        lines.extend(["## Python 模块关系", ""])
        if nodes:
            lines.extend(["### 模块", ""])
            lines.extend(f"- `{node['id']}` — `{node['path']}`" for node in nodes)
            lines.append("")
        if edges:
            lines.extend(["### 本地导入关系", ""])
            lines.extend(
                f"- `{edge['source']}` → `{edge['target']}`（第 {edge['line']} 行）"
                for edge in edges
            )
        else:
            lines.append("未发现项目内 Python 模块导入关系。")
        if module_map.get("skipped"):
            lines.extend(["", "未能解析的文件：", ""])
            lines.extend(f"- `{path}`" for path in module_map["skipped"])
        lines.append("")
    if report.get("context"):
        lines.extend(["## Shared context", "", report["context"], ""])
    if report.get("winner_note"):
        lines.extend(["## Winner note", "", report["winner_note"], ""])
    for agent in report.get("agents", []):
        lines.extend([f"## {agent['name']}", "",
                      f"Status: {agent['status']} · Elapsed: {agent['elapsed_seconds']:.3f}s", ""])
        if agent.get("error"):
            lines.extend([f"Execution detail: {agent['error']}", ""])
        lines.extend(["### Answer", "", agent.get("answer", ""), "", "### Tool activity", ""])
        tool_events = [event for event in agent.get("events", []) if event.get("kind") == "tool_call"]
        if tool_events:
            for event in tool_events:
                data = event.get("data", {})
                lines.append(f"- `{data.get('name', 'tool')}` — {event['label']}")
                details = {key: data[key] for key in ("arguments", "result") if key in data}
                if details:
                    lines.extend(["", "```json",
                                  json.dumps(details, ensure_ascii=False, indent=2), "```"])
        else:
            lines.append("No tool calls.")
        lines.extend(["", "### Produced files", ""])
        artifacts = agent.get("artifacts", [])
        if artifacts:
            for artifact in artifacts:
                lines.extend([f"#### {artifact['name']}", "", "```", artifact["content"].rstrip(), "```", ""])
        else:
            lines.append("No files produced.")
        annotation = agent.get("annotation", agent.get("annotations", ""))
        annotation = annotation or report.get("annotations", {}).get(agent["name"], "")
        if annotation:
            lines.extend(["### Annotation", "", annotation, ""])
    return "\n".join(lines).rstrip() + "\n"


def write_report(report, directory=None):
    """Save JSON and Markdown exports under a comparison-runs directory."""
    directory = Path(directory or ROOT / "comparison-runs")
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / f"{report['id']}.json"
    markdown_path = directory / f"{report['id']}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                         encoding="utf-8")
    markdown_path.write_text(export_markdown(report), encoding="utf-8")
    return json_path, markdown_path
