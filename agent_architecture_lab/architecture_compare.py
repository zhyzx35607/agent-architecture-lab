"""Compare explicit Agent architecture configurations without executing them."""

import html
from pathlib import Path

from .architecture_diagram import load_architecture, _normalize_agents


def compare_architectures(before: list[dict], after: list[dict]) -> dict:
    """Compare normalized Agent roles and explicitly declared handoff edges."""
    before_agents = _normalize_agents(before)
    after_agents = _normalize_agents(after)
    before_by_name = {agent["name"]: agent for agent in before_agents}
    after_by_name = {agent["name"]: agent for agent in after_agents}

    added_names = sorted(after_by_name.keys() - before_by_name.keys())
    removed_names = sorted(before_by_name.keys() - after_by_name.keys())
    shared_names = sorted(before_by_name.keys() & after_by_name.keys())

    edited_agents = [
        {
            "name": name,
            "before_role": before_by_name[name]["role"],
            "after_role": after_by_name[name]["role"],
        }
        for name in shared_names
        if before_by_name[name]["role"] != after_by_name[name]["role"]
    ]

    def handoffs(agents):
        return {
            (agent["name"], target)
            for agent in agents
            for target in agent["can_handoff_to"]
        }

    before_handoffs = handoffs(before_agents)
    after_handoffs = handoffs(after_agents)
    added_handoffs = sorted(after_handoffs - before_handoffs)
    removed_handoffs = sorted(before_handoffs - after_handoffs)

    result = {
        "added_agents": [after_by_name[name] for name in added_names],
        "removed_agents": [before_by_name[name] for name in removed_names],
        "edited_agents": edited_agents,
        "added_handoffs": [
            {"source": source, "target": target}
            for source, target in added_handoffs
        ],
        "removed_handoffs": [
            {"source": source, "target": target}
            for source, target in removed_handoffs
        ],
    }
    result["has_changes"] = any(result[key] for key in (
        "added_agents",
        "removed_agents",
        "edited_agents",
        "added_handoffs",
        "removed_handoffs",
    ))
    return result


def compare_architecture_configs(before_path: str | Path, after_path: str | Path) -> dict:
    """Load and compare two configs through the supported architecture parser."""
    return compare_architectures(
        load_architecture(before_path),
        load_architecture(after_path),
    )


def _display_text(value: str) -> str:
    flattened = " ".join(value.splitlines())
    return "".join(character for character in flattened if character.isprintable())


def _render_agent_rows(title: str, agents: list[dict]) -> list[str]:
    lines = [f"{title}（{len(agents)}）："]
    if not agents:
        lines.append("  无。")
        return lines
    for agent in agents:
        lines.append(
            f"  - {_display_text(agent['name'])}：{_display_text(agent['role'])}"
        )
    return lines


def _render_handoff_rows(title: str, handoffs: list[dict]) -> list[str]:
    lines = [f"{title}（{len(handoffs)}）："]
    if not handoffs:
        lines.append("  无。")
        return lines
    lines.extend(
        f"  - {_display_text(handoff['source'])} → {_display_text(handoff['target'])}"
        for handoff in handoffs
    )
    return lines


def render_architecture_comparison_terminal(result: dict) -> str:
    """Render a Chinese terminal report, including an explicit no-change state."""
    has_changes = bool(result.get("has_changes"))
    lines = [
        "Agent 架构配置差异",
        f"变更状态：{'有架构变化' if has_changes else '没有架构变化'}",
        "匹配规则：按 Agent 名称精确匹配；重命名会显示为移除和新增。",
        "",
    ]
    lines.extend(_render_agent_rows("新增 Agent", result.get("added_agents", [])))
    lines.append("")
    lines.extend(_render_agent_rows("移除 Agent", result.get("removed_agents", [])))
    lines.append("")
    edited_agents = result.get("edited_agents", [])
    lines.append(f"角色/职责修改（{len(edited_agents)}）：")
    if edited_agents:
        lines.extend(
            f"  - {_display_text(item['name'])}：{_display_text(item['before_role'])} → "
            f"{_display_text(item['after_role'])}"
            for item in edited_agents
        )
    else:
        lines.append("  无。")
    lines.append("")
    lines.extend(_render_handoff_rows("新增显式交接", result.get("added_handoffs", [])))
    lines.append("")
    lines.extend(_render_handoff_rows("移除显式交接", result.get("removed_handoffs", [])))
    if not has_changes:
        lines.extend(("", "没有架构变化。"))
    return "\n".join(lines) + "\n"


def _markdown_text(value: str) -> str:
    text = _display_text(value).replace("\\", "\\\\")
    for character in "`*_{}[]()#+-.!|":
        text = text.replace(character, f"\\{character}")
    return html.escape(text, quote=False).replace("~", "&#126;")


def _render_markdown_agents(title: str, agents: list[dict]) -> list[str]:
    lines = [f"## {title}", ""]
    if not agents:
        lines.extend(("无。", ""))
        return lines
    lines.extend(("| Agent | 角色/职责 |", "| --- | --- |"))
    lines.extend(
        f"| {_markdown_text(agent['name'])} | {_markdown_text(agent['role'])} |"
        for agent in agents
    )
    lines.append("")
    return lines


def _render_markdown_handoffs(title: str, handoffs: list[dict]) -> list[str]:
    lines = [f"## {title}", ""]
    if not handoffs:
        lines.extend(("无。", ""))
        return lines
    lines.extend(("| 源 Agent | 目标 Agent |", "| --- | --- |"))
    lines.extend(
        f"| {_markdown_text(item['source'])} | {_markdown_text(item['target'])} |"
        for item in handoffs
    )
    lines.append("")
    return lines


def render_architecture_comparison_markdown(result: dict) -> str:
    """Render the comparison as a complete Chinese Markdown report."""
    has_changes = bool(result.get("has_changes"))
    lines = [
        "# Agent 架构配置差异报告",
        "",
        f"- 变更状态：{'有架构变化' if has_changes else '没有架构变化'}",
        "- 匹配规则：按 Agent 名称精确匹配；重命名会显示为移除和新增。",
        "- 交接关系仅比较配置中显式声明的单向 `can_handoff_to` 边。",
        "",
    ]
    lines.extend(_render_markdown_agents("新增 Agent", result.get("added_agents", [])))
    lines.extend(_render_markdown_agents("移除 Agent", result.get("removed_agents", [])))

    edited_agents = result.get("edited_agents", [])
    lines.extend(("## 角色/职责修改", ""))
    if edited_agents:
        lines.extend(("| Agent | 基线角色/职责 | 当前角色/职责 |", "| --- | --- | --- |"))
        lines.extend(
            f"| {_markdown_text(item['name'])} | {_markdown_text(item['before_role'])} | "
            f"{_markdown_text(item['after_role'])} |"
            for item in edited_agents
        )
        lines.append("")
    else:
        lines.extend(("无。", ""))

    lines.extend(_render_markdown_handoffs(
        "新增显式交接", result.get("added_handoffs", [])
    ))
    lines.extend(_render_markdown_handoffs(
        "移除显式交接", result.get("removed_handoffs", [])
    ))
    if not has_changes:
        lines.extend(("没有架构变化。", ""))
    return "\n".join(lines)
