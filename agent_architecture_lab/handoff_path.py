"""Query shortest paths through an Agent architecture's handoff graph."""

from collections import deque
import json

from .architecture_diagram import _normalize_agents


_PATH_STATUSES = {
    "missing_source",
    "missing_target",
    "same",
    "unreachable",
    "found",
}


def build_handoff_graph(
    agents: list[dict], *, sort_targets: bool = True
) -> dict[str, list[str]]:
    """Build a stable directed graph from explicit ``can_handoff_to`` edges.

    Agent configuration is normalized with the same schema checks used by the
    architecture diagram renderer.  Duplicate handoff declarations are removed
    and, by default, each agent's outgoing targets are sorted by name.  Callers
    that need to present the configuration's declaration order can disable the
    sorting explicitly.
    """
    normalized = _normalize_agents(agents)
    graph = {}
    for agent in normalized:
        targets = list(dict.fromkeys(agent["can_handoff_to"]))
        if sort_targets:
            targets.sort()
        graph[agent["name"]] = targets
    return graph


def find_handoff_path(
    agents: list[dict], source: str, target: str, *, sort_targets: bool = True
) -> dict[str, object]:
    """Find a stable shortest directed handoff path between two Agents.

    The returned object contains only ``status``, ``path`` and
    ``shortest_paths``.  ``path`` is the lexicographically smallest shortest
    path, while ``shortest_paths`` counts all shortest paths.  Edges are only
    those explicitly declared by ``can_handoff_to``; reverse edges are never
    inferred.
    """
    if not isinstance(source, str) or not isinstance(target, str):
        raise ValueError("source and target must be strings")

    graph = build_handoff_graph(agents, sort_targets=sort_targets)
    if source not in graph:
        return {"status": "missing_source", "path": [], "shortest_paths": 0}
    if target not in graph:
        return {"status": "missing_target", "path": [], "shortest_paths": 0}
    if source == target:
        return {"status": "same", "path": [source], "shortest_paths": 1}

    distances = {source: 0}
    path_counts = {source: 1}
    parents: dict[str, str | None] = {source: None}
    pending = deque([source])

    while pending:
        current = pending.popleft()
        next_distance = distances[current] + 1
        for neighbor in graph[current]:
            if neighbor not in distances:
                distances[neighbor] = next_distance
                path_counts[neighbor] = path_counts[current]
                parents[neighbor] = current
                pending.append(neighbor)
            elif distances[neighbor] == next_distance:
                path_counts[neighbor] += path_counts[current]

    if target not in distances:
        return {"status": "unreachable", "path": [], "shortest_paths": 0}

    path = []
    current: str | None = target
    while current is not None:
        path.append(current)
        current = parents[current]
    path.reverse()
    return {
        "status": "found",
        "path": path,
        "shortest_paths": path_counts[target],
    }


def _normalize_path_result(result: dict) -> dict[str, object]:
    if not isinstance(result, dict):
        raise ValueError("handoff path result must be an object")

    status = result.get("status")
    if status not in _PATH_STATUSES:
        raise ValueError(f"unknown handoff path status: {status!r}")

    path = result.get("path")
    if not isinstance(path, list) or any(not isinstance(item, str) for item in path):
        raise ValueError("handoff path must be a list of strings")

    shortest_paths = result.get("shortest_paths")
    if type(shortest_paths) is not int or shortest_paths < 0:
        raise ValueError("handoff path shortest_paths must be a non-negative integer")

    if status in {"missing_source", "missing_target", "unreachable"}:
        if path or shortest_paths:
            raise ValueError(f"{status} handoff path must be empty")
    elif status == "same":
        if len(path) != 1 or shortest_paths != 1:
            raise ValueError("same handoff path must contain one Agent")
    elif not path or len(path) < 2 or shortest_paths < 1:
        raise ValueError("found handoff path must contain at least two Agents")

    return {
        "status": status,
        "path": list(path),
        "shortest_paths": shortest_paths,
    }


def _markdown_text(value: str) -> str:
    """Flatten and escape text before placing it in a Markdown report."""
    flattened = " ".join(value.splitlines())
    escaped = flattened.replace("\\", "\\\\")
    for character in "`*_{}[]()#+-.!|<>":
        escaped = escaped.replace(character, f"\\{character}")
    return escaped


def render_handoff_path_markdown(result: dict) -> str:
    """Render a path result as deterministic, safe Markdown."""
    normalized = _normalize_path_result(result)
    status = normalized["status"]
    path = normalized["path"]
    shortest_paths = normalized["shortest_paths"]

    lines = [
        "# Agent 角色交接路径",
        "",
        f"- 状态：`{status}`",
        f"- 最短路径数量：{shortest_paths}",
    ]
    if path:
        lines.append(
            "- 路径：" + " → ".join(_markdown_text(item) for item in path)
        )
    else:
        lines.append("- 路径：无可达路径")
    return "\n".join(lines) + "\n"


def export_handoff_path_json(result: dict) -> str:
    """Serialize a path result as stable UTF-8 JSON with a trailing newline."""
    normalized = _normalize_path_result(result)
    return json.dumps(
        normalized,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ) + "\n"


# Descriptive aliases for callers that use the more explicit function name.
find_shortest_handoff_path = find_handoff_path
query_handoff_path = find_handoff_path


__all__ = [
    "build_handoff_graph",
    "export_handoff_path_json",
    "find_handoff_path",
    "find_shortest_handoff_path",
    "query_handoff_path",
    "render_handoff_path_markdown",
]
