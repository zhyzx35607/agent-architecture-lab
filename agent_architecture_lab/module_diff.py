"""Compare local module maps and export a readable Markdown summary."""


_CHANGE_ORDER = {
    "node_added": 0,
    "node_deleted": 1,
    "path_changed": 2,
    "edge_added": 3,
    "edge_deleted": 4,
}


def _normalize_module_map(module_map, label):
    if not isinstance(module_map, dict):
        raise ValueError(f"{label} module map must be an object")

    if "nodes" not in module_map or "edges" not in module_map:
        raise ValueError(f"{label} module map must contain nodes and edges lists")
    nodes = module_map["nodes"]
    edges = module_map["edges"]
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ValueError(f"{label} module map nodes and edges must be lists")

    normalized_nodes = {}
    for node in nodes:
        if (not isinstance(node, dict) or not isinstance(node.get("id"), str)
                or not isinstance(node.get("path"), str)):
            raise ValueError(f"each {label} module node must have string id and path fields")
        module_id = node["id"]
        if module_id in normalized_nodes:
            raise ValueError(f"duplicate {label} module id: {module_id}")
        normalized_nodes[module_id] = {"id": module_id, "path": node["path"]}

    normalized_edges = set()
    for edge in edges:
        if (not isinstance(edge, dict) or not isinstance(edge.get("source"), str)
                or not isinstance(edge.get("target"), str)):
            raise ValueError(f"each {label} module edge must have string source and target fields")
        source = edge["source"]
        target = edge["target"]
        if source not in normalized_nodes or target not in normalized_nodes:
            raise ValueError(f"{label} module edge references an unknown node: {source} -> {target}")
        normalized_edges.add((source, target))

    return normalized_nodes, normalized_edges


def _edge_record(edge):
    source, target = edge
    return {"source": source, "target": target}


def compare_module_maps(before_map, after_map, before_label, after_label):
    """Return a deterministic, directed diff between two analyzer module maps."""
    if not isinstance(before_label, str) or not isinstance(after_label, str):
        raise ValueError("before_label and after_label must be strings")

    before_nodes, before_edges = _normalize_module_map(before_map, "before")
    after_nodes, after_edges = _normalize_module_map(after_map, "after")

    before_ids = set(before_nodes)
    after_ids = set(after_nodes)
    shared_ids = before_ids & after_ids

    added_nodes = [after_nodes[module_id] for module_id in sorted(after_ids - before_ids)]
    deleted_nodes = [before_nodes[module_id] for module_id in sorted(before_ids - after_ids)]
    changed_modules = [
        {
            "id": module_id,
            "before_path": before_nodes[module_id]["path"],
            "after_path": after_nodes[module_id]["path"],
        }
        for module_id in sorted(shared_ids)
        if before_nodes[module_id]["path"] != after_nodes[module_id]["path"]
    ]

    added_edges = sorted(after_edges - before_edges)
    deleted_edges = sorted(before_edges - after_edges)
    affected_changes = {}

    def add_change(module_id, kind, edge=None):
        change = {"kind": kind}
        if edge is not None:
            change.update(_edge_record(edge))
        affected_changes.setdefault(module_id, set()).add(
            (kind, edge[0] if edge else "", edge[1] if edge else "")
        )

    for node in added_nodes:
        add_change(node["id"], "node_added")
    for node in deleted_nodes:
        add_change(node["id"], "node_deleted")
    for node in changed_modules:
        add_change(node["id"], "path_changed")
    for edge in added_edges:
        add_change(edge[0], "edge_added", edge)
        add_change(edge[1], "edge_added", edge)
    for edge in deleted_edges:
        add_change(edge[0], "edge_deleted", edge)
        add_change(edge[1], "edge_deleted", edge)

    affected_modules = []
    for module_id in sorted(affected_changes):
        changes = []
        for kind, source, target in sorted(
                affected_changes[module_id],
                key=lambda item: (_CHANGE_ORDER[item[0]], item[1], item[2])):
            change = {"kind": kind}
            if kind in ("edge_added", "edge_deleted"):
                change.update({"source": source, "target": target})
            changes.append(change)
        affected_modules.append({
            "id": module_id,
            "before_path": before_nodes.get(module_id, {}).get("path"),
            "after_path": after_nodes.get(module_id, {}).get("path"),
            "changes": changes,
        })

    return {
        "before_label": before_label,
        "after_label": after_label,
        "added_nodes": added_nodes,
        "deleted_nodes": deleted_nodes,
        "changed_modules": changed_modules,
        "added_edges": [_edge_record(edge) for edge in added_edges],
        "deleted_edges": [_edge_record(edge) for edge in deleted_edges],
        "affected_modules": affected_modules,
    }


def _code(value):
    """Return a Markdown code span that safely contains the provided value."""
    value = " ".join(str(value).splitlines())
    longest_run = 0
    current_run = 0
    for character in value:
        if character == "`":
            current_run += 1
            longest_run = max(longest_run, current_run)
        else:
            current_run = 0
    delimiter = "`" * (longest_run + 1)
    padding = " " if value.startswith(("`", " ")) or value.endswith(("`", " ")) else ""
    return f"{delimiter}{padding}{value}{padding}{delimiter}"


def _format_path_transition(before_path, after_path):
    before = _code(before_path) if before_path is not None else "（无）"
    after = _code(after_path) if after_path is not None else "（无）"
    return f"{before} → {after}"


def _change_description(change):
    kind = change["kind"]
    if kind == "node_added":
        return "新增模块"
    if kind == "node_deleted":
        return "删除模块"
    if kind == "path_changed":
        return "模块路径变更"
    if kind == "edge_added":
        return f"新增依赖 {_code(change['source'])} → {_code(change['target'])}"
    return f"删除依赖 {_code(change['source'])} → {_code(change['target'])}"


def export_module_diff_markdown(report):
    """Render a module-diff report as Simplified Chinese Markdown."""
    if not isinstance(report, dict):
        raise ValueError("module diff report must be an object")

    before_label = report.get("before_label", "之前")
    after_label = report.get("after_label", "之后")
    fields = ("added_nodes", "deleted_nodes", "changed_modules", "added_edges",
              "deleted_edges", "affected_modules")
    if any(not isinstance(report.get(field, []), list) for field in fields):
        raise ValueError("module diff report entries must be lists")

    added_nodes = report.get("added_nodes", [])
    deleted_nodes = report.get("deleted_nodes", [])
    changed_modules = report.get("changed_modules", [])
    added_edges = report.get("added_edges", [])
    deleted_edges = report.get("deleted_edges", [])
    affected_modules = report.get("affected_modules", [])
    counts = (
        len(added_nodes), len(deleted_nodes), len(changed_modules),
        len(added_edges), len(deleted_edges), len(affected_modules),
    )

    lines = [
        "# 模块差异报告",
        "",
        f"比较范围：{_code(before_label)} → {_code(after_label)}",
        "",
        "## 差异摘要",
        "",
        f"- 新增模块：{counts[0]}",
        f"- 删除模块：{counts[1]}",
        f"- 路径变更模块：{counts[2]}",
        f"- 新增依赖关系：{counts[3]}",
        f"- 删除依赖关系：{counts[4]}",
        f"- 受影响模块：{counts[5]}",
    ]
    if not any(counts):
        lines.extend(["", "两个版本之间没有模块或依赖差异。"])

    lines.extend(["", "## 新增模块", ""])
    lines.extend(
        f"- {_code(node['id'])} — {_code(node['path'])}" for node in added_nodes
    )
    if not added_nodes:
        lines.append("无。")

    lines.extend(["", "## 删除模块", ""])
    lines.extend(
        f"- {_code(node['id'])} — {_code(node['path'])}" for node in deleted_nodes
    )
    if not deleted_nodes:
        lines.append("无。")

    lines.extend(["", "## 路径变更", ""])
    lines.extend(
        f"- {_code(module['id'])}："
        f"{_format_path_transition(module['before_path'], module['after_path'])}"
        for module in changed_modules
    )
    if not changed_modules:
        lines.append("无。")

    lines.extend(["", "## 新增依赖关系", ""])
    lines.extend(
        f"- {_code(edge['source'])} → {_code(edge['target'])}" for edge in added_edges
    )
    if not added_edges:
        lines.append("无。")

    lines.extend(["", "## 删除依赖关系", ""])
    lines.extend(
        f"- {_code(edge['source'])} → {_code(edge['target'])}" for edge in deleted_edges
    )
    if not deleted_edges:
        lines.append("无。")

    lines.extend(["", "## 受影响模块", ""])
    for module in affected_modules:
        descriptions = "、".join(_change_description(change) for change in module["changes"])
        paths = _format_path_transition(module["before_path"], module["after_path"])
        lines.append(f"- {_code(module['id'])}（路径：{paths}；变更：{descriptions}）")
    if not affected_modules:
        lines.append("无。")

    return "\n".join(lines).rstrip() + "\n"
