"""Typed models and parsing for handoff envelopes (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class TaskState(str, Enum):
    READY = "ready"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True)
class EvidenceReference:
    kind: str
    uri: str
    description: str
    required: bool = True

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "EvidenceReference":
        return cls(kind=value["kind"], uri=value["uri"], description=value["description"],
                   required=value.get("required", True))


@dataclass(frozen=True)
class ResourceBudget:
    tokens: int
    tool_calls: int
    wall_time_seconds: int

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ResourceBudget":
        return cls(value["tokens"], value["tool_calls"], value["wall_time_seconds"])


@dataclass(frozen=True)
class HandoffEnvelope:
    schema_version: str
    task_id: str
    parent_task_id: str | None
    from_agent: str
    to_agent: str
    state: TaskState
    previous_state: TaskState | None
    objective: str
    evidence: tuple[EvidenceReference, ...]
    unresolved_assumptions: tuple[str, ...]
    unresolved_risks: tuple[str, ...]
    budget: ResourceBudget
    budget_used: ResourceBudget

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "HandoffEnvelope":
        return cls(
            schema_version=value["schema_version"], task_id=value["task_id"],
            parent_task_id=value.get("parent_task_id"), from_agent=value["from_agent"],
            to_agent=value["to_agent"], state=TaskState(value["state"]),
            previous_state=TaskState(value["previous_state"]) if value.get("previous_state") else None,
            objective=value["objective"],
            evidence=tuple(EvidenceReference.from_dict(item) for item in value.get("evidence", [])),
            unresolved_assumptions=tuple(value.get("unresolved_assumptions", [])),
            unresolved_risks=tuple(value.get("unresolved_risks", [])),
            budget=ResourceBudget.from_dict(value["budget"]),
            budget_used=ResourceBudget.from_dict(value["budget_used"]),
        )
