"""Import, inspect, and copy portable Workflow Canvas definitions."""

from copy import deepcopy
from pathlib import Path

import yaml

from agent_architecture_lab.workflow_canvas.engine import dump_workflow, validate_workflow
from agent_architecture_lab.workflow_canvas.store import CanvasWorkflowStore


_TEXT_FIELDS = {
    "prompt": (("template", "提示模板"),),
    "output": (("template", "输出模板"),),
    "approval": (("instructions", "确认说明"), ("editable_fields", "可编辑字段")),
    "human_edit": (("instructions", "编辑说明"), ("editable_fields", "可编辑字段")),
    "file_write": (("path", "输出路径"), ("template", "写入模板")),
    "tool": (("tool", "工具"),),
    "condition": (("field", "比较字段"), ("operator", "比较规则"), ("value", "比较值")),
    "list_iteration": (("items", "列表来源字段"), ("item_variable", "当前项变量"),
                       ("subflow", "子流程图")),
}
_TEXT_CONFIG_FIELDS = {
    ("prompt", "template"), ("output", "template"),
    ("approval", "instructions"), ("human_edit", "instructions"),
    ("file_write", "path"), ("file_write", "template"),
    ("tool", "tool"), ("condition", "field"), ("condition", "operator"),
    ("list_iteration", "items"), ("list_iteration", "item_variable"),
}


def _read(source):
    if isinstance(source, dict):
        return deepcopy(source)
    if isinstance(source, Path):
        text = source.read_text(encoding="utf-8")
    elif isinstance(source, str):
        candidate = Path(source)
        if "\n" not in source and candidate.is_file():
            text = candidate.read_text(encoding="utf-8")
        else:
            text = source
    else:
        raise TypeError("工作流来源必须是 YAML 文本、文件路径或 mapping")
    return yaml.safe_load(text)


def _is_missing(node, kind, field):
    if field not in node:
        return True
    value = node[field]
    if (kind, field) in _TEXT_CONFIG_FIELDS:
        return isinstance(value, str) and not value.strip()
    if field == "editable_fields":
        return value == []
    if field == "value":
        return value is None
    if field == "subflow":
        return not isinstance(value, dict) or not isinstance(value.get("nodes"), list) or not value["nodes"]
    return False


def _walk_nodes(nodes, prefix=""):
    for node in nodes:
        if not isinstance(node, dict):
            continue
        identifier = node.get("id")
        path = f"{prefix}.{identifier}" if prefix else identifier
        yield node, path
        if node.get("type") == "list_iteration":
            subflow = node.get("subflow")
            if isinstance(subflow, dict) and isinstance(subflow.get("nodes"), list):
                yield from _walk_nodes(subflow["nodes"], path)


def _missing(workflow):
    nodes = workflow.get("nodes")
    if not isinstance(nodes, list):
        return []
    missing = []
    for node, path in _walk_nodes(nodes):
        kind = node.get("type")
        if not isinstance(kind, str):
            continue
        for field, label in _TEXT_FIELDS.get(kind, ()):
            if _is_missing(node, kind, field):
                missing.append({"node": path, "field": field, "label": label})
    return missing


def _fill_preview_placeholders(workflow):
    """Fill only absent required values in a private copy to check the graph."""
    nodes = workflow.get("nodes")
    if not isinstance(nodes, list):
        return
    placeholders = {
        "template": "[待填写模板]",
        "instructions": "[待填写说明]",
        "editable_fields": ["content"],
        "path": "output.txt",
        "tool": "classify_ticket",
        "field": "input.value",
        "operator": "equals",
        "value": "[待填写比较值]",
        "items": "input.items",
        "item_variable": "item",
    }
    for node, _ in _walk_nodes(nodes):
        kind = node.get("type")
        if not isinstance(kind, str):
            continue
        for field, _label in _TEXT_FIELDS.get(kind, ()):
            if not _is_missing(node, kind, field):
                continue
            if field == "subflow":
                node[field] = {
                    "name": "待填写子流程",
                    "nodes": [{"id": "placeholder", "type": "output", "template": "占位"}],
                    "edges": [],
                }
            elif kind == "condition" and field == "value" and node.get("operator") == "greater_than":
                node[field] = 0
            else:
                node[field] = deepcopy(placeholders[field])


def inspect(source):
    """Return an ordered import preview, missing required node config, and errors.

    Preview intentionally accepts incomplete node configuration. Other workflow
    structure is checked with the same strict validator used by canvas save/run.
    """
    try:
        workflow = _read(source)
    except (OSError, TypeError, yaml.YAMLError, ValueError) as error:
        return {"workflow": None, "steps": [], "missing_required": [], "errors": [str(error)]}

    if not isinstance(workflow, dict):
        return {
            "workflow": workflow if isinstance(workflow, list) else None,
            "steps": [],
            "missing_required": [],
            "errors": ["工作流必须是 YAML mapping"],
        }

    raw_nodes = workflow.get("nodes")
    steps = [
        {
            "id": node.get("id"),
            "type": node.get("type"),
            "label": node.get("label") or node.get("id") or node.get("type") or "未命名节点",
        }
        for node in raw_nodes if isinstance(node, dict)
    ] if isinstance(raw_nodes, list) else []
    missing = _missing(workflow)
    errors = []
    candidate = deepcopy(workflow)
    _fill_preview_placeholders(candidate)
    try:
        validate_workflow(candidate)
    except (TypeError, ValueError) as error:
        errors.append(str(error))
    return {
        "workflow": workflow,
        "steps": steps,
        "missing_required": missing,
        "errors": errors,
    }


def portable(source):
    """Load and strictly validate a portable definition, preserving its data."""
    workflow = _read(source)
    return deepcopy(validate_workflow(workflow))


def copy_for_import(source, name):
    """Return a validated, renamed independent copy suitable for store.create."""
    copied = portable(source)
    copied["name"] = CanvasWorkflowStore._validate_name(name)
    return deepcopy(validate_workflow(copied))


def export_yaml(source):
    """Serialize a complete, strictly validated workflow as shareable YAML."""
    return dump_workflow(portable(source))


__all__ = ["copy_for_import", "export_yaml", "inspect", "portable"]
