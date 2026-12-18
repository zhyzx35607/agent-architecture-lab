"""Mermaid export for validated Workflow Canvas graphs."""

from .engine import missing_node_configuration, validate_workflow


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


def node_details(workflow, node_id):
    """Return a machine-readable description of one validated workflow node."""
    validate_workflow(workflow, allow_missing_configuration=True)
    node = next((item for item in workflow["nodes"] if item["id"] == node_id), None)
    if node is None:
        raise ValueError(f"Workflow has no node with id: {node_id}")

    configuration = {
        key: value for key, value in node.items()
        if key not in {"id", "type", "label", "x", "y", "layout"}
    }
    label = node.get("label")
    label = label.strip() if isinstance(label, str) and label.strip() else node["id"]
    edges = workflow.get("edges", [])
    missing_configuration = missing_node_configuration(node)
    return {
        "id": node["id"],
        "label": label,
        "type": node["type"],
        "configuration": configuration,
        "missing_configuration": missing_configuration,
        "inputs": [
            {
                "from": edge["from"],
                "input": edge.get("input", "input"),
                "when": edge.get("when"),
            }
            for edge in edges if edge["to"] == node_id
        ],
        "outputs": [
            {
                "to": edge["to"],
                "input": edge.get("input", "input"),
                "when": edge.get("when"),
            }
            for edge in edges if edge["from"] == node_id
        ],
        "configuration_prompt": (
            f"节点“{label}”（{node['type']}）缺少必填配置：{'、'.join(missing_configuration)}。请补充后再继续。"
            if missing_configuration else None
        ),
    }
