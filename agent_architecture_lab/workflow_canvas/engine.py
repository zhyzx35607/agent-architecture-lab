"""Small directed workflow graph used by the Workflow Canvas editor."""

import json
import math
import os
import re
from pathlib import Path
from time import perf_counter

import yaml

from shared_sdk.openai_stdlib import OpenAIClient

_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_TEMPLATE = re.compile(r"\{\{\s*([A-Za-z][A-Za-z0-9_-]*)\s*\}\}")
_TYPES = {"prompt", "tool", "router", "reviewer", "output"}
_TOOLS = {"classify_ticket"}


def validate_workflow(workflow):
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
        if kind not in _TYPES:
            raise ValueError(f"Node {identifier} has an unsupported type")
        for coordinate in ("x", "y"):
            value = node.get(coordinate, 0)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"Node {identifier} {coordinate} position must be a number")
        if kind in {"prompt", "output"}:
            field = "template"
            if not isinstance(node.get(field), str) or not node[field].strip():
                raise ValueError(f"Node {identifier} needs a {field}")
        if kind == "prompt" and "model" in node and (
            not isinstance(node["model"], str) or not node["model"].strip()
        ):
            raise ValueError(f"Node {identifier} model must be a non-empty string")
        if kind == "tool" and node.get("tool") not in _TOOLS:
            raise ValueError(f"Node {identifier} needs a supported tool ({', '.join(sorted(_TOOLS))})")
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

    edges = workflow.get("edges", [])
    if not isinstance(edges, list):
        raise ValueError("Workflow edges must be a list")
    occupied_inputs = set()
    for edge in edges:
        if not isinstance(edge, dict):
            raise ValueError("Each edge must be a YAML mapping")
        source, target = edge.get("from"), edge.get("to")
        if source not in identifiers:
            raise ValueError(f"Edge references missing source node: {source}")
        if target not in identifiers:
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


def load_workflow(source):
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
    return validate_workflow(yaml.safe_load(text))


def dump_workflow(workflow):
    """Serialize a validated workflow as readable, stable YAML."""
    validate_workflow(workflow)
    return yaml.safe_dump(workflow, sort_keys=False, allow_unicode=True, default_flow_style=False)


def _string(value):
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _render(template, values, node_id):
    def replace(match):
        key = match.group(1)
        if key not in values:
            raise ValueError(f"Node {node_id} references unavailable value '{key}'")
        return _string(values[key])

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
    route = source.get("route") if isinstance(source, dict) else source
    return route == edge["when"]


def run_workflow(workflow, inputs=None, on_event=lambda event: None):
    """Run each graph node once and report its visible output and elapsed time."""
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
    outputs = {}
    model_client = None

    for identifier in topological_order(workflow):
        node = nodes[identifier]
        kind = node["type"]
        started = perf_counter()
        on_event({"step": identifier, "type": kind, "status": "running"})
        active_edges = [edge for edge in incoming_edges[identifier] if _edge_matches(edge, outputs)]
        if incoming_edges[identifier] and not active_edges:
            output = None
            status = "skipped"
        else:
            node_inputs = {
                edge.get("input", "input"): outputs[edge["from"]]
                for edge in active_edges
            }
            values = {**inputs, **outputs, **node_inputs}
            if kind == "prompt":
                prompt = _render(node["template"], values, identifier)
                if node.get("model") and os.environ.get("OPENAI_API_KEY"):
                    if model_client is None:
                        model_client = OpenAIClient()
                    output = model_client.chat_completions(
                        node["model"], [{"role": "user", "content": prompt}]
                    ).text
                else:
                    output = prompt
            elif kind == "tool":
                output = _classify_ticket(values)
            elif kind == "router":
                output = _route(node, values)
            elif kind == "reviewer":
                output = _review(values, node.get("criteria", ["category", "priority"]))
            else:
                output = _render(node["template"], values, identifier)
            status = "complete"
        outputs[identifier] = output
        event = {
            "step": identifier,
            "type": kind,
            "status": status,
            "output": output if status == "complete" else "Not selected by router",
            "duration_ms": round((perf_counter() - started) * 1000, 2),
        }
        on_event(event)
    return outputs
