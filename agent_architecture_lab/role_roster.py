"""从 Agent 架构配置生成中文职责清单。"""

from pathlib import Path

from .architecture_compare import _markdown_text
from .architecture_diagram import _normalize_agents, load_architecture


def load_role_roster(path: str | Path) -> list[dict]:
    """读取架构 JSON，并只返回职责清单所需的公开字段。

    架构文件由现有的架构加载器解析和校验，因此额外字段不会进入返回值，
    也不会被执行。
    """
    return load_architecture(path, allow_missing_role=True)


def parse_role_responsibilities(agents: list[dict]) -> list[dict]:
    """将 Agent 配置规范化为名称和职责两列。"""
    normalized = _normalize_agents(agents, allow_missing_role=True)
    return [
        {
            "name": agent["name"],
            "responsibility": agent["role"] or "未提供职责",
        }
        for agent in normalized
    ]


def render_role_roster_markdown(agents: list[dict]) -> str:
    """渲染完整的中文 Agent 职责清单 Markdown 文档。"""
    responsibilities = parse_role_responsibilities(agents)
    lines = [
        "# Agent 职责清单",
        "",
        "| 角色名称 | 职责 |",
        "| --- | --- |",
    ]
    lines.extend(
        "| {} | {} |".format(
            _markdown_text(item["name"]),
            _markdown_text(item["responsibility"]),
        )
        for item in responsibilities
    )
    return "\n".join(lines) + "\n"

