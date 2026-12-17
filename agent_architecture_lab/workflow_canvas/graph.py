"""Mermaid export for validated Workflow Canvas graphs."""

from .engine import validate_workflow


def _mermaid_text(value):
    return (" ".join(value.splitlines()).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("|", "&#124;"))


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
            lines.append(f"    {source} -->|{_mermaid_text(edge_label)}| {target}")
        else:
            lines.append(f"    {source} --> {target}")
    return "\n".join(lines) + "\n"
