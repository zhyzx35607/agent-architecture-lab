"""从显式 JSON 配置加载 Agent 架构并导出 Mermaid Markdown。"""

import json
from pathlib import Path


def _normalize_agents(agents: object) -> list[dict]:
    if not isinstance(agents, list) or not agents:
        raise ValueError("架构配置中的 agents 必须是非空列表。")

    normalized = []
    names = set()
    for index, agent in enumerate(agents, start=1):
        if not isinstance(agent, dict):
            raise ValueError(f"第 {index} 个 Agent 必须是 JSON 对象。")

        name = agent.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"第 {index} 个 Agent 的 name 必须是非空字符串。")
        if name in names:
            raise ValueError("架构配置中的 Agent 名称不能重复。")
        names.add(name)

        role = agent.get("role")
        if not isinstance(role, str) or not role.strip():
            raise ValueError(f"第 {index} 个 Agent 的 role 必须是非空字符串。")

        targets = agent.get("can_handoff_to", [])
        if not isinstance(targets, list) or any(
            not isinstance(target, str) for target in targets
        ):
            raise ValueError(
                f"第 {index} 个 Agent 的 can_handoff_to 必须是字符串列表。"
            )

        normalized.append({
            "name": name,
            "role": role,
            "can_handoff_to": list(targets),
        })

    for index, agent in enumerate(normalized, start=1):
        if any(target not in names for target in agent["can_handoff_to"]):
            raise ValueError(
                f"第 {index} 个 Agent 的 can_handoff_to 包含未定义的目标。"
            )
    return normalized


def load_architecture(path: str | Path) -> list[dict]:
    """只读取 JSON 中的名称、角色和显式交接关系，不执行配置内容。"""
    try:
        source = Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError, TypeError):
        raise ValueError("无法读取架构 JSON 文件，请检查路径和 UTF-8 编码。") from None

    try:
        architecture = json.loads(source)
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("架构配置不是有效的 JSON。") from None

    if not isinstance(architecture, dict):
        raise ValueError("架构配置必须是包含 agents 列表的 JSON 对象。")
    return _normalize_agents(architecture.get("agents"))


def _mermaid_label(value: str) -> str:
    reserved = '&<>"\'`|\\[]{}()#'
    flattened = " ".join(value.splitlines())
    return "".join(
        f"#{ord(character)};"
        if character in reserved or not character.isprintable()
        else character
        for character in flattened
    )


def render_architecture_markdown(agents: list[dict]) -> str:
    """将显式 Agent 交接关系渲染为完整的 Mermaid Markdown 文档。"""
    normalized = _normalize_agents(agents)
    identifiers = {
        agent["name"]: f"agent_{index}"
        for index, agent in enumerate(normalized)
    }
    lines = [
        "# Agent 架构图",
        "",
        "箭头仅表示 can_handoff_to 显式声明的单向交接关系。",
        "",
        "```mermaid",
        "flowchart LR",
    ]
    for agent in normalized:
        lines.append(
            f'    {identifiers[agent["name"]]}["{_mermaid_label(agent["name"])}'
            f'<br/>角色：{_mermaid_label(agent["role"])}"]'
        )

    emitted_edges = set()
    for agent in normalized:
        for target in agent["can_handoff_to"]:
            edge = (agent["name"], target)
            if edge not in emitted_edges:
                lines.append(
                    f"    {identifiers[agent['name']]} --> {identifiers[target]}"
                )
                emitted_edges.add(edge)
    lines.extend(["```", ""])
    return "\n".join(lines)


def build_handoff_graph(agents: list[dict]) -> dict[str, list[str]]:
    """Build the explicit Agent handoff graph without importing eagerly."""
    from .handoff_path import build_handoff_graph as _build_handoff_graph

    return _build_handoff_graph(agents)


def find_handoff_path(
    agents: list[dict], source: str, target: str
) -> dict[str, object]:
    """Find a shortest path through the explicit Agent handoff graph."""
    from .handoff_path import find_handoff_path as _find_handoff_path

    return _find_handoff_path(agents, source, target)


def find_shortest_handoff_path(
    agents: list[dict], source: str, target: str
) -> dict[str, object]:
    """Alias for :func:`find_handoff_path`."""
    return find_handoff_path(agents, source, target)


def query_handoff_path(
    agents: list[dict], source: str, target: str
) -> dict[str, object]:
    """Alias for :func:`find_handoff_path`."""
    return find_handoff_path(agents, source, target)


def render_handoff_path_markdown(result: dict) -> str:
    """Render a handoff path result as Markdown."""
    from .handoff_path import (
        render_handoff_path_markdown as _render_handoff_path_markdown,
    )

    return _render_handoff_path_markdown(result)


def export_handoff_path_json(result: dict) -> str:
    """Serialize a handoff path result as stable JSON."""
    from .handoff_path import export_handoff_path_json as _export_handoff_path_json

    return _export_handoff_path_json(result)
