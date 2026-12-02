"""Structural and semantic validation with stable, source-located diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .models import TaskState

TRANSITIONS = {
    TaskState.READY: {TaskState.IN_PROGRESS, TaskState.BLOCKED, TaskState.FAILED},
    TaskState.IN_PROGRESS: {TaskState.BLOCKED, TaskState.COMPLETED, TaskState.FAILED},
    TaskState.BLOCKED: {TaskState.IN_PROGRESS, TaskState.FAILED},
    TaskState.COMPLETED: set(), TaskState.FAILED: set(),
}
REQUIRED_FIELDS = {"schema_version", "task_id", "from_agent", "to_agent", "state", "objective",
                   "evidence", "unresolved_assumptions", "unresolved_risks", "budget", "budget_used"}
BUDGET_FIELDS = ("tokens", "tool_calls", "wall_time_seconds")


@dataclass(frozen=True, order=True)
class Diagnostic:
    code: str
    path: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path, "message": self.message}


def validate_envelope(data: Any) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    def add(code: str, path: str, message: str) -> None:
        diagnostics.append(Diagnostic(code, path, message))

    if not isinstance(data, dict):
        return [Diagnostic("type", "$", "envelope must be a JSON object")]
    for key in sorted(REQUIRED_FIELDS - data.keys()):
        add("required", f"$.{key}", "required field is missing")
    version = data.get("schema_version")
    if version is not None and version not in {"1.0", "1.1"}:
        add("schema_version", "$.schema_version", "supported versions are 1.0 and 1.1")
    for key in ("task_id", "from_agent", "to_agent", "objective"):
        if key in data and (not isinstance(data[key], str) or not data[key].strip()):
            add("type", f"$.{key}", "must be a non-empty string")
    try:
        state = TaskState(data.get("state"))
    except (ValueError, TypeError):
        state = None
        if "state" in data:
            add("enum", "$.state", "unknown task state")
    prev_raw = data.get("previous_state")
    if prev_raw is not None:
        try:
            previous = TaskState(prev_raw)
            if state is not None and state not in TRANSITIONS[previous]:
                add("transition", "$.state", f"transition from {previous.value} to {state.value} is not allowed")
        except (ValueError, TypeError):
            add("enum", "$.previous_state", "unknown task state")
    if state in {TaskState.IN_PROGRESS, TaskState.BLOCKED, TaskState.COMPLETED, TaskState.FAILED} and prev_raw is None:
        add("transition", "$.previous_state", "previous_state is required when state is not ready")
    parent = data.get("parent_task_id")
    if parent is not None and (not isinstance(parent, str) or not parent.strip() or parent == data.get("task_id")):
        add("parent_link", "$.parent_task_id", "must identify a distinct parent task")
    if parent is None and data.get("parent_required") is True:
        add("parent_link", "$.parent_task_id", "parent task linkage is required")
    evidence = data.get("evidence", [])
    if not isinstance(evidence, list):
        add("type", "$.evidence", "must be an array")
    else:
        for index, item in enumerate(evidence):
            path = f"$.evidence[{index}]"
            if not isinstance(item, dict):
                add("type", path, "evidence reference must be an object")
                continue
            for field in ("kind", "uri", "description"):
                if not isinstance(item.get(field), str) or not item[field].strip():
                    add("required_evidence", f"{path}.{field}", "required evidence field must be a non-empty string")
        if data.get("evidence_required", True) and not any(isinstance(item, dict) and item.get("required", True) for item in evidence):
            add("required_evidence", "$.evidence", "at least one required evidence reference is required")
    for name in ("unresolved_assumptions", "unresolved_risks"):
        items = data.get(name)
        if not isinstance(items, list) or any(not isinstance(item, str) or not item.strip() for item in items):
            add("type", f"$.{name}", "must be an array of non-empty strings")
    for name in ("budget", "budget_used"):
        obj = data.get(name)
        if not isinstance(obj, dict):
            continue
        for field in BUDGET_FIELDS:
            value = obj.get(field)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                add("budget", f"$.{name}.{field}", "must be a non-negative integer")
    if isinstance(data.get("budget"), dict) and isinstance(data.get("budget_used"), dict):
        for field in BUDGET_FIELDS:
            limit, used = data["budget"].get(field), data["budget_used"].get(field)
            if isinstance(limit, int) and not isinstance(limit, bool) and isinstance(used, int) and not isinstance(used, bool) and used > limit:
                add("budget_exceeded", f"$.budget_used.{field}", "used amount exceeds the declared budget")
    return sorted(diagnostics)
