"""Small directed workflow graph used by the Workflow Canvas editor."""

import json
import math
import os
import re
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from time import perf_counter

import yaml

from shared_sdk.openai_stdlib import OpenAIClient
from agent_architecture_lab.human_edit_step import validate_editable_fields
from agent_architecture_lab.run_cost_view import usage_for_prompt

_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_TEMPLATE = re.compile(r"\{\{\s*([A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z][A-Za-z0-9_-]*)*)\s*\}\}")
_TYPES = {"prompt", "tool", "router", "condition", "reviewer", "approval", "file_write", "output",
          "list_iteration", "human_edit"}
_TOOLS = {"classify_ticket", "prepare_application"}
_FIELD = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z][A-Za-z0-9_-]*)*$")
_CONDITION_OPERATORS = {"equals", "greater_than", "contains"}
_MISSING = object()
_REQUIRED_NODE_FIELDS = {
    "prompt": ("template",),
    "output": ("template",),
    "approval": ("instructions", "editable_fields"),
    "human_edit": ("instructions", "editable_fields"),
    "file_write": ("path", "template"),
    "tool": ("tool",),
    "condition": ("field", "operator", "value"),
    "list_iteration": ("items", "item_variable", "subflow"),
}

def _utc_timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class ApprovalRequired(Exception):
    """Raised with a serializable checkpoint when a workflow needs review."""

    def __init__(self, step, instructions, fields, outputs):
        super().__init__(f"Workflow is waiting for approval at {step}")
        self.step = step
        self.instructions = instructions
        self.fields = fields
        self.outputs = outputs


class HumanEditRequired(Exception):
    """Raised with the original values and checkpoint when a workflow needs editing."""

    def __init__(self, step, instructions, fields, outputs):
        super().__init__(f"Workflow is waiting for human editing at {step}")
        self.step = step
        self.instructions = instructions
        self.fields = fields
        self.outputs = outputs


def missing_node_configuration(node):
    """Return required configuration keys that are absent or blank."""
    if not isinstance(node, dict) or not isinstance(node.get("type"), str):
        return []
    missing = []
    for field in _REQUIRED_NODE_FIELDS.get(node["type"], ()):
        value = node.get(field)
        if value is None:
            missing.append(field)
        elif field == "value":
            if node.get("operator") == "greater_than" and isinstance(value, str) and not value.strip():
                missing.append(field)
        elif field == "editable_fields":
            if isinstance(value, list) and not value:
                missing.append(field)
        elif field == "subflow":
            if isinstance(value, dict) and (
                value.get("nodes") is None
                or isinstance(value["nodes"], list) and not value["nodes"]
            ):
                missing.append(field)
        elif isinstance(value, str) and not value.strip():
            missing.append(field)
    return missing


def _missing_configuration_keys(node):
    """Return required configuration keys that are not present on the node."""
    if not isinstance(node, dict) or not isinstance(node.get("type"), str):
        return []
    return [
        field for field in _REQUIRED_NODE_FIELDS.get(node["type"], ())
        if field not in node
    ]


def validate_workflow(workflow, *, allow_missing_configuration=False):
    """Validate the compact canvas YAML format and its directed graph."""
    if not isinstance(workflow, dict):
        raise ValueError("Workflow must be a YAML mapping")
    if not isinstance(workflow.get("name"), str) or not workflow["name"].strip():
        raise ValueError("Workflow needs a name")
    nodes = workflow.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("Workflow needs at least one node")

    identifiers = set()
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError("Each node must be a YAML mapping")
        identifier = node.get("id")
        if not isinstance(identifier, str) or not _ID.fullmatch(identifier):
            raise ValueError("Node ids must start with a letter and contain only letters, digits, _ or -")
        if identifier in identifiers:
            raise ValueError(f"Duplicate node id: {identifier}")
        identifiers.add(identifier)
        kind = node.get("type")
        if not isinstance(kind, str) or kind not in _TYPES:
            raise ValueError(f"Node {identifier} has an unsupported type")
        for coordinate in ("x", "y"):
            value = node.get(coordinate, 0)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"Node {identifier} {coordinate} position must be a number")
        missing_configuration = (
            set(_missing_configuration_keys(node)) if allow_missing_configuration else set()
        )
        if kind in {"prompt", "output"}:
            field = "template"
            if field in missing_configuration:
                pass
            elif not isinstance(node.get(field), str) or not node[field].strip():
                raise ValueError(f"Node {identifier} needs a {field}")
        if kind == "prompt" and "model" in node and (
            not isinstance(node["model"], str) or not node["model"].strip()
        ):
            raise ValueError(f"Node {identifier} model must be a non-empty string")
        if kind == "approval":
            if "instructions" in missing_configuration:
                pass
            elif not isinstance(node.get("instructions"), str) or not node["instructions"].strip():
                raise ValueError(f"Node {identifier} needs approval instructions")
            fields = node.get("editable_fields")
            if "editable_fields" in missing_configuration:
                pass
            elif (not isinstance(fields, list) or not fields
                    or any(not isinstance(field, str) or not _ID.fullmatch(field) for field in fields)
                    or len(fields) != len(set(fields))):
                raise ValueError(f"Node {identifier} editable_fields must be a non-empty list of unique field names")
        if kind == "human_edit":
            if "instructions" in missing_configuration:
                pass
            elif not isinstance(node.get("instructions"), str) or not node["instructions"].strip():
                raise ValueError(f"人工编辑节点 {identifier} 需要填写说明文字")
            if "editable_fields" in missing_configuration:
                pass
            else:
                validate_editable_fields(node.get("editable_fields"), identifier)
        if kind == "file_write":
            for field in ("path", "template"):
                if field in missing_configuration:
                    continue
                if not isinstance(node.get(field), str) or not node[field].strip():
                    raise ValueError(f"Node {identifier} needs a non-empty {field}")
        if kind == "tool" and "tool" not in missing_configuration and (
            not isinstance(node.get("tool"), str) or node["tool"] not in _TOOLS
        ):
            raise ValueError(f"Node {identifier} needs a supported tool ({', '.join(sorted(_TOOLS))})")
        if kind == "condition":
            if "field" in missing_configuration:
                pass
            elif not isinstance(node.get("field"), str) or not _FIELD.fullmatch(node["field"]):
                raise ValueError(f"条件节点 {identifier} 需要比较字段，可填写如 application.amount")
            if "operator" in missing_configuration:
                pass
            elif not isinstance(node.get("operator"), str) or node["operator"] not in _CONDITION_OPERATORS:
                raise ValueError(f"条件节点 {identifier} 的比较规则无效")
            if "value" in missing_configuration:
                continue
            value = node.get("value")
            if node.get("operator") == "greater_than":
                _number(value, identifier, "比较值")
            elif node.get("operator") == "contains" and not isinstance(value, str):
                raise ValueError(f"条件节点 {identifier} 的“包含”比较值必须是文本")
            elif node.get("operator") == "equals" and (
                value is None or not isinstance(value, (str, int, float, bool))
            ):
                raise ValueError(f"条件节点 {identifier} 的比较值必须是文本、数字或布尔值")
            elif node.get("operator") == "equals" and isinstance(value, (int, float)) and not isinstance(value, bool):
                _number(value, identifier, "比较值")
            elif "operator" in missing_configuration and not isinstance(value, (str, int, float, bool)):
                raise ValueError(f"条件节点 {identifier} 的比较值必须是文本、数字或布尔值")
        if kind == "router":
            if "field" in node and not isinstance(node["field"], str):
                raise ValueError(f"Node {identifier} router field must be a name")
            routes = node.get("routes", {})
            if not isinstance(routes, dict) or any(
                not isinstance(key, str) or not isinstance(route, str) for key, route in routes.items()
            ):
                raise ValueError(f"Node {identifier} routes must map values to route names")
        if kind == "reviewer" and "criteria" in node and (
            not isinstance(node["criteria"], list)
            or any(not isinstance(field, str) for field in node["criteria"])
        ):
            raise ValueError(f"Node {identifier} criteria must be a list of required field names")
        if kind == "list_iteration":
            source = node.get("items")
            if "items" not in missing_configuration and (
                not isinstance(source, str) or not _FIELD.fullmatch(source)
            ):
                raise ValueError(f"列表循环节点 {identifier} 需要列表来源字段，例如 names")
            item_variable = node.get("item_variable")
            if "item_variable" not in missing_configuration and (
                not isinstance(item_variable, str) or not _ID.fullmatch(item_variable)
            ):
                raise ValueError(f"列表循环节点 {identifier} 需要有效的当前项变量名")
            if item_variable == "iteration_index":
                raise ValueError(f"列表循环节点 {identifier} 的当前项变量不能使用 iteration_index")
            subflow = node.get("subflow")
            if "subflow" in missing_configuration and not isinstance(subflow, dict):
                continue
            if not isinstance(subflow, dict):
                raise ValueError(f"列表循环节点 {identifier} 需要子流程图")
            subflow_name = subflow.get("name", f"{identifier} 子流程")
            if not isinstance(subflow_name, str) or not subflow_name.strip():
                raise ValueError(f"列表循环节点 {identifier} 的子流程需要名称")
            subflow_nodes = subflow.get("nodes")
            if "subflow" in missing_configuration:
                subflow_edges = subflow.get("edges", [])
                if not isinstance(subflow_edges, list):
                    raise ValueError("Workflow edges must be a list")
                if subflow_edges:
                    raise ValueError(f"列表循环节点 {identifier} 的子流程连线需要已有节点")
                continue
            if not isinstance(subflow_nodes, list) or any(
                isinstance(child, dict) and child.get("type") == "list_iteration" for child in subflow_nodes
            ):
                raise ValueError("首版列表循环不支持嵌套循环")
            validate_workflow({
                "name": subflow_name,
                "nodes": subflow_nodes,
                "edges": subflow.get("edges", []),
            }, allow_missing_configuration=allow_missing_configuration)

    edges = workflow.get("edges", [])
    if not isinstance(edges, list):
        raise ValueError("Workflow edges must be a list")
    occupied_inputs = set()
    for edge in edges:
        if not isinstance(edge, dict):
            raise ValueError("Each edge must be a YAML mapping")
        source, target = edge.get("from"), edge.get("to")
        if not isinstance(source, str) or source not in identifiers:
            raise ValueError(f"Edge references missing source node: {source}")
        if not isinstance(target, str) or target not in identifiers:
            raise ValueError(f"Edge references missing target node: {target}")
        port = edge.get("input", "input")
        if not isinstance(port, str) or not _ID.fullmatch(port):
            raise ValueError("Edge input names must start with a letter and contain only letters, digits, _ or -")
        if "when" in edge and not isinstance(edge["when"], str):
            raise ValueError("Edge when value must be a string")
        slot = (target, port)
        if slot in occupied_inputs:
            raise ValueError(f"Node {target} has more than one edge for input '{port}'")
        occupied_inputs.add(slot)

    for node in nodes:
        if node["type"] != "condition":
            continue
        branches = [edge.get("when") for edge in edges if edge.get("from") == node["id"]]
        if len(branches) != 2 or set(branches) not in ({"false", "true"}, {"default", "true"}):
            raise ValueError(f"条件节点 {node['id']} 需要各配置且仅配置一个成立出口和一个默认出口")

    topological_order(workflow)
    return workflow


def topological_order(workflow):
    """Return node ids in stable graph order, raising a readable cycle error."""
    nodes = workflow.get("nodes", [])
    identifiers = [node.get("id") for node in nodes if isinstance(node, dict)]
    index = {identifier: position for position, identifier in enumerate(identifiers)}
    incoming = {identifier: 0 for identifier in identifiers}
    outgoing = {identifier: [] for identifier in identifiers}
    for edge in workflow.get("edges", []):
        source, target = edge.get("from"), edge.get("to")
        if source in outgoing and target in incoming:
            outgoing[source].append(target)
            incoming[target] += 1
    ready = [identifier for identifier in identifiers if incoming[identifier] == 0]
    ordered = []
    while ready:
        ready.sort(key=index.__getitem__)
        current = ready.pop(0)
        ordered.append(current)
        for target in outgoing[current]:
            incoming[target] -= 1
            if incoming[target] == 0:
                ready.append(target)
    if len(ordered) != len(identifiers):
        cyclic = [identifier for identifier in identifiers if incoming[identifier] > 0]
        raise ValueError("Workflow contains a cycle involving: " + ", ".join(cyclic))
    return ordered


def load_workflow(source, *, allow_missing_configuration=False):
    """Load and validate workflow YAML from a string or filesystem path."""
    if isinstance(source, Path):
        text = source.read_text(encoding="utf-8")
    elif isinstance(source, str):
        candidate = Path(source)
        if "\n" not in source and candidate.is_file():
            text = candidate.read_text(encoding="utf-8")
        else:
            text = source
    else:
        raise TypeError("Workflow source must be YAML text or a Path")
    return validate_workflow(yaml.safe_load(text), allow_missing_configuration=allow_missing_configuration)


def dump_workflow(workflow):
    """Serialize a validated workflow as readable, stable YAML."""
    validate_workflow(workflow)
    return yaml.safe_dump(workflow, sort_keys=False, allow_unicode=True, default_flow_style=False)


def _string(value):
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _number(value, node_id, label):
    if isinstance(value, bool):
        raise ValueError(f"节点 {node_id} 的{label}必须是有限数字")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"节点 {node_id} 的{label}必须是有限数字") from None
    if not number.is_finite():
        raise ValueError(f"节点 {node_id} 的{label}必须是有限数字")
    return number


def _field_value(field, values):
    value = values
    for key in field.split("."):
        if not isinstance(value, dict) or key not in value:
            return _MISSING
        value = value[key]
    return value


def _condition_matches(node, values):
    node_id = node["id"]
    actual = _field_value(node["field"], values)
    expected = node["value"]
    operator = node["operator"]
    available = actual is not _MISSING
    if not available:
        actual = None
        matched = False
    elif operator == "equals":
        matched = actual == expected and isinstance(actual, bool) == isinstance(expected, bool)
    elif operator == "contains":
        if not isinstance(actual, str):
            raise ValueError(f"条件节点 {node_id} 的“文本包含”规则需要文本字段")
        matched = expected in actual
    else:
        actual_number = _number(actual, node_id, "实际值")
        expected_number = _number(expected, node_id, "比较值")
        matched = actual_number > expected_number
    branch = "true" if matched else "default"
    return {
        "field": node["field"],
        "actual": actual,
        "field_available": available,
        "operator": operator,
        "expected": expected,
        "matched": matched,
        "branch": branch,
        "route": branch,
    }


def _render(template, values, node_id):
    def replace(match):
        path = match.group(1).split(".")
        value = values
        for key in path:
            if not isinstance(value, dict) or key not in value:
                raise ValueError(f"Node {node_id} references unavailable value '{match.group(1)}'")
            value = value[key]
        return _string(value)

    return _TEMPLATE.sub(replace, template)


def _classify_ticket(values):
    request = _string(values.get("text", values.get("request", values.get("input", ""))))
    text = request.casefold()
    if any(word in text for word in ("outage", "urgent", "down", "locked out", "cannot log in")):
        category, priority, reason = "technical", "high", "Service access or availability is blocked."
    elif any(word in text for word in ("bill", "billing", "charge", "refund", "invoice", "payment")):
        category, priority, reason = "billing", "medium", "The request concerns a payment or invoice."
    elif any(word in text for word in ("account", "password", "profile", "login")):
        category, priority, reason = "account", "medium", "The request concerns account access or details."
    else:
        category, priority, reason = "general", "low", "No urgent support signal was found."
    return {"category": category, "priority": priority, "reason": reason, "request": request}


def _prepare_application(values):
    source = values.get("input", values.get("application", values))
    if not isinstance(source, dict):
        raise ValueError("申请准备节点需要申请字段映射")
    amount = source.get("amount")
    _number(amount, "prepare_application", "申请金额")
    applicant = source.get("applicant", "申请人")
    purpose = source.get("purpose", "未填写")
    return {
        "applicant": applicant,
        "amount": amount,
        "purpose": purpose,
        "summary": f"申请人：{applicant}\n申请金额：{_string(amount)} 元\n申请事由：{purpose}",
    }


def _route(node, values):
    source = values.get("triage", values.get("input", {}))
    if isinstance(source, dict):
        result = dict(source)
        field = node.get("field", "priority")
        value = source.get(field, "")
    else:
        result = {"summary": _string(source)}
        value = ""
    routes = node.get("routes", {"high": "urgent", "default": "standard"})
    result["route"] = routes.get(str(value), routes.get("default", str(value)))
    return result


def _review(values, criteria):
    source = values.get("triage", values.get("input", ""))
    missing = [field for field in criteria if not isinstance(source, dict) or not source.get(field)]
    approved = not missing
    feedback = "Triage fields are complete." if approved else "Missing fields: " + ", ".join(missing)
    return {
        "approved": approved,
        "feedback": feedback,
        "triage": source,
    }


def _edge_matches(edge, outputs):
    source = outputs.get(edge["from"])
    if source is None:
        return False
    if "when" not in edge:
        return True
    route = source.get("route", source.get("branch")) if isinstance(source, dict) else source
    if route is None:
        route = source
    condition_result = isinstance(source, dict) and "matched" in source and "branch" in source
    selected = source["branch"] if condition_result else route
    requested = "default" if condition_result and edge["when"] == "false" else edge["when"]
    return selected == requested


def _workspace_file(root, value, node_id):
    """Resolve a workflow output path without allowing it outside its workspace."""
    workspace = Path(root).resolve(strict=True)
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Node {node_id} file path must stay inside the workflow workspace")
    target = workspace / relative
    resolved = target.resolve(strict=False)
    try:
        resolved.relative_to(workspace)
    except ValueError:
        raise ValueError(f"Node {node_id} file path must stay inside the workflow workspace") from None
    current = workspace
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise ValueError(f"Node {node_id} file path cannot use symbolic links")
    return resolved


def _iteration_items(value, node_id, source):
    if value is _MISSING or value is None:
        return []
    if isinstance(value, list):
        return list(enumerate(value, 1))
    if isinstance(value, str):
        return [
            (index, line.strip())
            for index, line in enumerate(value.splitlines(), 1)
            if line.strip()
        ]
    raise ValueError(f"列表循环节点 {node_id} 的来源“{source}”必须是数组或多行文本")


def _iteration_output(subflow, outputs):
    outgoing = {edge["from"] for edge in subflow.get("edges", [])}
    leaves = [node["id"] for node in subflow["nodes"] if node["id"] not in outgoing]
    leaf_outputs = {identifier: outputs[identifier] for identifier in leaves if identifier in outputs}
    if len(leaf_outputs) == 1:
        return next(iter(leaf_outputs.values()))
    return leaf_outputs


def run_workflow(workflow, inputs=None, on_event=lambda event: None, *, workspace_root=None,
                 checkpoint=None, pause_on_approval=False):
    """Run a graph, optionally stopping at a human approval checkpoint."""
    validate_workflow(workflow)
    inputs = {} if inputs is None else inputs
    if not isinstance(inputs, dict):
        raise ValueError("Workflow inputs must be a mapping")
    nodes = {node["id"]: node for node in workflow["nodes"]}
    outgoing_edges = {identifier: [] for identifier in nodes}
    incoming_edges = {identifier: [] for identifier in nodes}
    for edge in workflow.get("edges", []):
        outgoing_edges[edge["from"]].append(edge)
        incoming_edges[edge["to"]].append(edge)
    outputs = {} if checkpoint is None else deepcopy(checkpoint.get("outputs", {}))
    is_retry = bool(checkpoint and checkpoint.get("retry"))
    resume_step = None if checkpoint is None or is_retry else checkpoint.get("step")
    restart_step = None if checkpoint is None or not is_retry else checkpoint.get("step")
    step_inputs = {} if checkpoint is None else checkpoint.get("step_inputs", {})
    resumed_fields = None if checkpoint is None else checkpoint.get(
        "submitted_fields", checkpoint.get("approved_fields")
    )
    original_fields = None if checkpoint is None else checkpoint.get("original_fields")
    order = topological_order(workflow)
    if restart_step is not None:
        if restart_step not in nodes:
            raise ValueError("Retry checkpoint references a missing node")
        if not isinstance(step_inputs, dict):
            raise ValueError("Retry checkpoint step inputs must be a mapping")
        order = order[order.index(restart_step):]
    elif resume_step is not None:
        if resume_step not in nodes:
            raise ValueError("Approval checkpoint references a missing node")
        if nodes[resume_step]["type"] not in {"approval", "human_edit"} or not isinstance(resumed_fields, dict):
            raise ValueError("Human checkpoint is invalid")
        order = order[order.index(resume_step):]
    model_client = None

    for identifier in order:
        node = nodes[identifier]
        kind = node["type"]
        started = perf_counter()
        started_at = _utc_timestamp()
        artifact_path = None
        active_edges = [edge for edge in incoming_edges[identifier] if _edge_matches(edge, outputs)]
        node_inputs = {
            edge.get("input", "input"): outputs[edge["from"]]
            for edge in active_edges
        }
        values = {**inputs, **outputs, **node_inputs}
        if identifier == restart_step:
            values = deepcopy(step_inputs)
        event_inputs = deepcopy(values)
        usage_record = None
        on_event({
            "step": identifier, "type": kind, "status": "running",
            "started_at": started_at, "ended_at": None, "duration_ms": None,
            "inputs": event_inputs,
        })
        if incoming_edges[identifier] and not active_edges:
            output = None
            status = "skipped"
        else:
            if kind == "prompt":
                prompt = _render(node["template"], values, identifier)
                if node.get("model") and os.environ.get("OPENAI_API_KEY"):
                    if model_client is None:
                        model_client = OpenAIClient()
                    model_result = model_client.chat_completions(
                        node["model"], [{"role": "user", "content": prompt}]
                    )
                    output = model_result.text
                    usage_record = usage_for_prompt(
                        node["model"], prompt, output, model_result.usage
                    )
                else:
                    output = prompt
                    if node.get("model"):
                        usage_record = usage_for_prompt(node["model"], prompt, output)
            elif kind == "tool":
                if node["tool"] == "classify_ticket":
                    output = _classify_ticket(values)
                else:
                    output = _prepare_application(values)
            elif kind == "router":
                output = _route(node, values)
            elif kind == "condition":
                output = _condition_matches(node, values)
            elif kind == "reviewer":
                output = _review(values, node.get("criteria", ["category", "priority"]))
            elif kind == "approval":
                fields = node["editable_fields"]
                if identifier == resume_step:
                    if set(resumed_fields) != set(fields):
                        raise ValueError(f"Approval for {identifier} must include exactly: {', '.join(fields)}")
                    output = resumed_fields
                else:
                    review_fields = {}
                    for field in fields:
                        if field not in values:
                            raise ValueError(f"Approval node {identifier} references unavailable field '{field}'")
                        review_fields[field] = values[field]
                    if not pause_on_approval:
                        raise ValueError(f"Node {identifier} needs a persistent approval run")
                    on_event({
                        "step": identifier, "type": kind, "status": "pending_approval",
                        "output": review_fields, "instructions": node["instructions"],
                        "started_at": started_at, "ended_at": _utc_timestamp(),
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                        "inputs": event_inputs,
                    })
                    raise ApprovalRequired(identifier, node["instructions"], review_fields, outputs)
            elif kind == "human_edit":
                fields = node["editable_fields"]
                if identifier == resume_step:
                    if set(resumed_fields) != set(fields):
                        raise ValueError(f"人工编辑节点 {identifier} 必须提交全部且仅提交：{', '.join(fields)}")
                    output = resumed_fields
                    original_fields = original_fields or {}
                else:
                    original_fields = {}
                    for field in fields:
                        if field not in values:
                            raise ValueError(f"人工编辑节点 {identifier} 找不到字段“{field}”")
                        original_fields[field] = values[field]
                    if not pause_on_approval:
                        raise ValueError(f"人工编辑节点 {identifier} 需要可恢复的画布运行")
                    on_event({
                        "step": identifier, "type": kind, "status": "pending_human_edit",
                        "output": deepcopy(original_fields), "instructions": node["instructions"],
                        "started_at": started_at, "ended_at": _utc_timestamp(),
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                        "inputs": event_inputs,
                    })
                    raise HumanEditRequired(identifier, node["instructions"], original_fields, outputs)
            elif kind == "list_iteration":
                source = node["items"]
                items = _iteration_items(_field_value(source, values), identifier, source)
                subflow = {
                    "name": node["subflow"].get("name", f"{identifier} 子流程"),
                    "nodes": node["subflow"]["nodes"],
                    "edges": node["subflow"].get("edges", []),
                }
                output = []
                for iteration_index, item in items:
                    iteration_started = perf_counter()
                    iteration_started_at = _utc_timestamp()
                    running_item = {
                        "index": iteration_index,
                        "input": item,
                        "status": "running",
                        "outputs": {},
                        "started_at": iteration_started_at,
                        "ended_at": None,
                        "duration_ms": None,
                    }
                    on_event({
                        "step": identifier,
                        "type": "list_iteration",
                        "status": "running",
                        "iteration": iteration_index,
                        "iterations": [*output, running_item],
                        "started_at": started_at, "ended_at": None,
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                        "inputs": event_inputs,
                    })
                    on_event({
                        "step": identifier,
                        "type": "list_iteration_item",
                        "status": "running",
                        "iteration": iteration_index,
                        "input": item,
                        "started_at": iteration_started_at, "ended_at": None,
                        "duration_ms": None, "inputs": {"item": deepcopy(item)},
                    })
                    iteration_inputs = {
                        **values,
                        node["item_variable"]: item,
                        "iteration_index": iteration_index,
                    }

                    def emit_iteration_event(event):
                        nested_event = deepcopy(event)
                        nested_event["step"] = f"{identifier}[{iteration_index}].{event['step']}"
                        nested_event["parent_step"] = identifier
                        nested_event["iteration"] = iteration_index
                        on_event(nested_event)

                    try:
                        iteration_outputs = run_workflow(
                            subflow,
                            iteration_inputs,
                            on_event=on_event,
                            workspace_root=workspace_root,
                        )
                    except Exception as exc:
                        message = str(exc).strip() or type(exc).__name__
                        result = {
                            "index": iteration_index,
                            "input": item,
                            "status": "error",
                            "outputs": {},
                            "output": message[:500],
                            "error": message[:500],
                            "started_at": iteration_started_at,
                            "ended_at": _utc_timestamp(),
                            "duration_ms": round((perf_counter() - iteration_started) * 1000, 2),
                        }
                        output.append(result)
                        on_event({
                            "step": identifier,
                            "type": "list_iteration",
                            "status": "running",
                            "iteration": iteration_index,
                            "iterations": list(output),
                            "started_at": started_at, "ended_at": None,
                            "duration_ms": round((perf_counter() - started) * 1000, 2),
                            "inputs": event_inputs,
                        })
                        on_event({
                            "step": identifier,
                            "type": "list_iteration_item",
                            "status": "error",
                            "iteration": iteration_index,
                            "input": item,
                            "outputs": {},
                            "output": message[:500],
                            "error": message[:500],
                            "started_at": iteration_started_at,
                            "ended_at": result["ended_at"],
                            "duration_ms": result["duration_ms"],
                            "inputs": {"item": deepcopy(item)},
                        })
                        continue
                    item_output = _iteration_output(subflow, iteration_outputs)
                    result = {
                        "index": iteration_index,
                        "input": item,
                        "status": "complete",
                        "outputs": iteration_outputs,
                        "output": item_output,
                        "started_at": iteration_started_at,
                        "ended_at": _utc_timestamp(),
                        "duration_ms": round((perf_counter() - iteration_started) * 1000, 2),
                    }
                    output.append(result)
                    on_event({
                        "step": identifier,
                        "type": "list_iteration",
                        "status": "running",
                        "iteration": iteration_index,
                        "iterations": list(output),
                        "started_at": started_at, "ended_at": None,
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                        "inputs": event_inputs,
                    })
                    on_event({
                        "step": identifier,
                        "type": "list_iteration_item",
                        "status": "complete",
                        "iteration": iteration_index,
                        "input": item,
                        "outputs": iteration_outputs,
                        "output": item_output,
                        "started_at": result["started_at"],
                        "ended_at": result["ended_at"],
                        "duration_ms": result["duration_ms"],
                        "inputs": {"item": deepcopy(item)},
                    })
            elif kind == "file_write":
                content = _render(node["template"], values, identifier)
                root = Path.cwd() if workspace_root is None else Path(workspace_root)
                path = _workspace_file(root, _render(node["path"], values, identifier), identifier)
                path.parent.mkdir(parents=True, exist_ok=True)
                path = _workspace_file(root, _render(node["path"], values, identifier), identifier)
                path.write_text(content, encoding="utf-8")
                artifact_path = path.relative_to(Path(root).resolve()).as_posix()
                output = content
            else:
                output = _render(node["template"], values, identifier)
            status = "complete"
        if status == "complete":
            outputs[identifier] = output
        else:
            outputs.pop(identifier, None)
        event = {
            "step": identifier,
            "type": kind,
            "status": status,
            "output": output if status == "complete" else "未被所选分支执行",
            "started_at": started_at,
            "ended_at": _utc_timestamp(),
            "duration_ms": round((perf_counter() - started) * 1000, 2),
            "inputs": event_inputs,
        }
        if usage_record is not None:
            event["model"] = usage_record["model"]
            event["usage"] = {
                "input_tokens": usage_record["input_tokens"],
                "output_tokens": usage_record["output_tokens"],
                "total_tokens": usage_record["total_tokens"],
                "source": usage_record["source"],
            }
            event["estimated_cost_usd"] = usage_record["estimated_cost_usd"]
            event["price_source"] = usage_record["price_source"]
        if kind == "condition" and status == "complete":
            event["comparison"] = output
            event["selected_route"] = output["route"]
        if artifact_path is not None:
            event["path"] = artifact_path
        if kind == "list_iteration" and status == "complete" and not output:
            event["message"] = "无待处理项"
        if kind == "list_iteration" and status == "complete":
            event["iterations"] = list(output)
        if kind == "human_edit" and status == "complete":
            event["original_output"] = deepcopy(original_fields or {})
            event["edited_output"] = deepcopy(output)
        on_event(event)
    return outputs
