"""Compatibility helpers for querying and rendering Agent handoff paths."""

from pathlib import Path

from .architecture_diagram import _mermaid_label, _normalize_agents, load_architecture
from .handoff_path import (
    _normalize_path_result,
    find_handoff_path as _find_handoff_path,
)


_MISSING = object()


def _resolve_endpoints(
    source=_MISSING,
    target=_MISSING,
    *,
    start=_MISSING,
    end=_MISSING,
):
    if source is _MISSING:
        source = start
    elif start is not _MISSING and source != start:
        raise ValueError("source and start must identify the same role")

    if target is _MISSING:
        target = end
    elif end is not _MISSING and target != end:
        raise ValueError("target and end must identify the same role")

    return source, target


def find_handoff_path(
    agents: list[dict],
    source=_MISSING,
    target=_MISSING,
    *,
    start=_MISSING,
    end=_MISSING,
    sort_targets: bool = True,
) -> dict[str, object]:
    """Find a shortest path using the canonical handoff-path implementation.

    ``start`` and ``end`` remain accepted as keyword aliases for older callers;
    the returned object always contains only ``status``, ``path`` and
    ``shortest_paths``.
    """
    source, target = _resolve_endpoints(
        source, target, start=start, end=end
    )
    if source is _MISSING or target is _MISSING:
        raise ValueError("source and target must be provided")
    return _find_handoff_path(
        agents, source, target, sort_targets=sort_targets
    )


def find_architecture_handoff_path(
    config: str | Path,
    source=_MISSING,
    target=_MISSING,
    *,
    start=_MISSING,
    end=_MISSING,
    sort_targets: bool = True,
) -> dict[str, object]:
    """Load an architecture JSON file and query its explicit handoff graph."""
    source, target = _resolve_endpoints(
        source, target, start=start, end=end
    )
    if source is _MISSING or target is _MISSING:
        raise ValueError("source and target must be provided")
    return find_handoff_path(
        load_architecture(config), source, target, sort_targets=sort_targets
    )


def _path_agents(agents: list[dict], path: list[str]) -> list[dict]:
    by_name = {agent["name"]: agent for agent in agents}
    try:
        return [by_name[name] for name in path]
    except KeyError as exc:
        raise ValueError("交接路径包含未定义的角色。") from exc


def _path_edges(agents: list[dict], path: list[str]) -> list[tuple[str, str]]:
    by_name = {agent["name"]: agent for agent in agents}
    edges = []
    for source, target in zip(path, path[1:]):
        if source not in by_name or target not in by_name:
            raise ValueError("交接路径包含未定义的角色。")
        if target not in by_name[source]["can_handoff_to"]:
            raise ValueError(f"交接路径包含未声明的方向：{source} -> {target}")
        edges.append((source, target))
    return edges


def render_handoff_mermaid(agents: list[dict], result: dict) -> str:
    """Render only the roles and explicit edges in a handoff path result."""
    normalized = _normalize_agents(agents)
    result = _normalize_path_result(result)
    status = result["status"]
    path = result["path"]

    if status in {"missing_source", "missing_target", "unreachable"}:
        reason = {
            "missing_source": "入口角色不存在",
            "missing_target": "目标角色不存在",
            "unreachable": "入口角色无法沿显式方向到达目标角色",
        }[status]
        return f"flowchart LR\n    %% 未生成交接路径图：{reason}\n"
    if status == "same" and len(path) != 1:
        raise ValueError("同角色交接路径必须只包含一个角色。")
    if status == "found" and len(path) < 2:
        raise ValueError("已找到的交接路径至少包含两个角色。")

    path_agents = _path_agents(normalized, path)
    path_edges = _path_edges(normalized, path)
    identifiers = {
        agent["name"]: f"agent_{index}"
        for index, agent in enumerate(path_agents)
    }
    lines = ["flowchart LR"]
    for agent in path_agents:
        lines.append(
            f'    {identifiers[agent["name"]]}["{_mermaid_label(agent["name"])}'
            f'<br/>职责：{_mermaid_label(agent["role"])}"]'
        )
    lines.extend(
        f"    {identifiers[source]} --> {identifiers[target]}"
        for source, target in path_edges
    )
    return "\n".join(lines) + "\n"


def render_handoff_markdown(
    agents: list[dict],
    source=_MISSING,
    target=_MISSING,
    result: dict | None = None,
    *,
    start=_MISSING,
    end=_MISSING,
) -> str:
    """Render a selected handoff path as Chinese Markdown and Mermaid."""
    source, target = _resolve_endpoints(
        source, target, start=start, end=end
    )
    if source is _MISSING or target is _MISSING:
        raise ValueError("source and target must be provided")

    normalized = _normalize_agents(agents)
    if result is None:
        result = _find_handoff_path(normalized, source, target)
    result = _normalize_path_result(result)
    status = result["status"]
    path = result["path"]
    shortest_paths = result["shortest_paths"]

    if status == "same" and (source != target or path != [source]):
        raise ValueError("同角色交接路径与入口或目标角色不一致。")
    if status == "found" and (
        not path or path[0] != source or path[-1] != target
    ):
        raise ValueError("交接路径与入口或目标角色不一致。")
    if status in {"missing_source", "missing_target", "unreachable"} and path:
        raise ValueError("不可达交接路径不能包含角色。")

    status_text = {
        "found": "已找到",
        "same": "入口与目标相同",
        "missing_source": "入口角色不存在",
        "missing_target": "目标角色不存在",
        "unreachable": "不可达",
    }[status]
    lines = [
        "# Agent 交接路径",
        "",
        "路径关系严格来自配置中的 `can_handoff_to` 显式单向声明，不根据职责文字或运行时行为推断。",
        "",
        f"- 入口角色：`{source}`",
        f"- 目标角色：`{target}`",
        f"- 查询结果：{status_text}",
        f"- 等长最短路径数量：{shortest_paths}",
    ]
    if path:
        lines.append(f"- 展示路径：`{' → '.join(path)}`")
        lines.extend(("", "## 角色与职责"))
        for index, agent in enumerate(_path_agents(normalized, path), start=1):
            lines.append(f"{index}. **{agent['name']}**：{agent['role']}")
        if len(path) > 1:
            lines.extend(("", "## 交接关系"))
            lines.extend(
                f"- `{source}` → `{target}`"
                for source, target in _path_edges(normalized, path)
            )
    else:
        lines.append("- 展示路径：无")
        lines.extend(("", "未找到沿显式交接方向可达的路径。"))
    lines.extend(
        (
            "",
            "## 路径流程图",
            "",
            "```mermaid",
            render_handoff_mermaid(normalized, result).rstrip("\n"),
            "```",
            "",
        )
    )
    return "\n".join(lines)


find_architecture_path = find_handoff_path
find_shortest_handoff_path = find_handoff_path
query_handoff_path = find_handoff_path
query_architecture_handoff_path = find_architecture_handoff_path
render_architecture_handoff_mermaid = render_handoff_mermaid
render_architecture_handoff_markdown = render_handoff_markdown
render_handoff_path_markdown = render_handoff_markdown


__all__ = [
    "find_architecture_handoff_path",
    "find_architecture_path",
    "find_handoff_path",
    "find_shortest_handoff_path",
    "query_architecture_handoff_path",
    "query_handoff_path",
    "render_architecture_handoff_markdown",
    "render_architecture_handoff_mermaid",
    "render_handoff_markdown",
    "render_handoff_mermaid",
    "render_handoff_path_markdown",
]
