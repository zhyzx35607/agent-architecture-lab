"""Diagram and Markdown export for validated Workflow Canvas graphs."""

from pathlib import PurePath

from .engine import validate_workflow


def _mermaid_text(value):
    return (" ".join(value.splitlines()).replace("#", "#35;").replace("&", "&amp;")
            .replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
            .replace("|", "#124;"))


def export_mermaid(workflow):
    """Render a Workflow Canvas workflow as a Mermaid flowchart."""
    validate_workflow(workflow)
    nodes = workflow["nodes"]
    node_ids = {node["id"]: f"node_{index}" for index, node in enumerate(nodes)}

    lines = ["flowchart TD"]
    for node in nodes:
        label = node.get("label")
        label = label.strip() if isinstance(label, str) and label.strip() else node["id"]
        lines.append(
            f'    {node_ids[node["id"]]}["{_mermaid_text(label)}<br/>'
            f'{_mermaid_text(node["id"])} ({_mermaid_text(node["type"])})"]'
        )
    for edge in workflow.get("edges", []):
        source = node_ids[edge["from"]]
        target = node_ids[edge["to"]]
        edge_label = edge.get("when")
        if edge.get("input"):
            edge_label = f"{edge_label} · {edge['input']}" if edge_label else edge["input"]
        if edge_label:
            lines.append(f'    {source} -->|"{_mermaid_text(edge_label)}"| {target}')
        else:
            lines.append(f"    {source} --> {target}")
    return "\n".join(lines) + "\n"


def _markdown_text(value):
    text = str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for character in ("\\", "`", "*", "_", "[", "]", "(", ")", "#", "+", "-", "!", "{", "}", "~"):
        text = text.replace(character, "\\" + character)
    return "<br/>".join(text.replace("|", "&#124;").splitlines())


def export_markdown(workflow, *, source=None):
    """Document a static workflow definition using its existing Mermaid graph."""
    mermaid = export_mermaid(workflow)
    lines = [f'# 流程定义：{_markdown_text(workflow["name"])}', ""]
    if source is not None:
        source_text = source.as_posix() if isinstance(source, PurePath) else str(source).replace("\\", "/")
        lines.extend([f"源示例：{_markdown_text(source_text)}", ""])
    lines.extend([
        "> 本文展示工作流的静态定义，不是运行轨迹；节点与连线均来自定义，不代表已执行的步骤或结果。",
        "",
    ])
    if any(node["type"] == "list_iteration" for node in workflow["nodes"]):
        lines.extend(["> 列表循环仅展示父节点，不展开子流程。", ""])
    lines.extend([
        "## 流程图",
        "",
        "```mermaid",
        mermaid.rstrip("\n"),
        "```",
        "",
        "## 节点",
        "",
        "| 节点 ID | 类型（type） | 标签（label） |",
        "| --- | --- | --- |",
    ])
    for node in workflow["nodes"]:
        label = node.get("label")
        label = label if isinstance(label, str) else ""
        values = (node["id"], node["type"], label)
        lines.append("| " + " | ".join(_markdown_text(value) for value in values) + " |")
    lines.extend([
        "",
        "## 连线",
        "",
        "| 起点（from） | 终点（to） | 条件（when） | 输入（input） |",
        "| --- | --- | --- | --- |",
    ])
    for edge in workflow.get("edges", []):
        values = (edge["from"], edge["to"], edge.get("when", ""), edge.get("input", ""))
        lines.append("| " + " | ".join(_markdown_text(value) for value in values) + " |")
    if not workflow.get("edges"):
        lines.extend(["", "暂无定义连线。"])
    return "\n".join(lines) + "\n"
