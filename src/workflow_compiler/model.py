"""Validated input model for agent workflows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class WorkflowError(ValueError):
    """The workflow document does not match the supported schema."""


@dataclass(frozen=True)
class InputContract:
    name: str
    type: str
    required: bool = True


@dataclass(frozen=True)
class OutputContract:
    name: str
    type: str


@dataclass(frozen=True)
class Reference:
    input: str
    step: str
    output: str


@dataclass(frozen=True)
class ExecutionPolicy:
    retries: int = 0
    timeout_seconds: float | None = None


@dataclass(frozen=True)
class Step:
    id: str
    inputs: tuple[InputContract, ...]
    outputs: tuple[OutputContract, ...]
    references: tuple[Reference, ...]
    policy: ExecutionPolicy


@dataclass(frozen=True)
class Workflow:
    name: str
    inputs: tuple[InputContract, ...]
    steps: tuple[Step, ...]


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise WorkflowError(f"{label} must be an object")
    return value


def _string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorkflowError(f"{label} must be a non-empty string")
    return value


def _contracts(raw: Any, label: str, *, inputs: bool) -> tuple[Any, ...]:
    if not isinstance(raw, list):
        raise WorkflowError(f"{label} must be a list")
    result = []
    names = set()
    for index, item in enumerate(raw):
        item = _object(item, f"{label}[{index}]")
        name = _string(item.get("name"), f"{label}[{index}].name")
        type_name = _string(item.get("type"), f"{label}[{index}].type")
        if name in names:
            raise WorkflowError(f"duplicate contract name {name!r} in {label}")
        names.add(name)
        if inputs:
            required = item.get("required", True)
            if not isinstance(required, bool):
                raise WorkflowError(f"{label}[{index}].required must be a boolean")
            result.append(InputContract(name, type_name, required))
        else:
            result.append(OutputContract(name, type_name))
    return tuple(result)


def parse_workflow(data: Any) -> Workflow:
    """Parse a JSON-compatible object and reject malformed or ambiguous models."""
    raw = _object(data, "workflow")
    name = _string(raw.get("name"), "workflow.name")
    workflow_inputs = _contracts(raw.get("inputs", []), "workflow.inputs", inputs=True)
    raw_steps = raw.get("steps")
    if not isinstance(raw_steps, list):
        raise WorkflowError("workflow.steps must be a list")
    steps = []
    ids = set()
    for index, value in enumerate(raw_steps):
        item = _object(value, f"workflow.steps[{index}]")
        step_id = _string(item.get("id"), f"workflow.steps[{index}].id")
        if step_id in ids:
            raise WorkflowError(f"duplicate step id {step_id!r}")
        ids.add(step_id)
        step_inputs = _contracts(item.get("inputs", []), f"step {step_id}.inputs", inputs=True)
        step_outputs = _contracts(item.get("outputs", []), f"step {step_id}.outputs", inputs=False)
        raw_refs = item.get("with", {})
        if not isinstance(raw_refs, dict):
            raise WorkflowError(f"step {step_id}.with must be an object")
        refs = []
        for input_name, reference in raw_refs.items():
            input_name = _string(input_name, f"step {step_id} input reference")
            ref = _string(reference, f"step {step_id}.with.{input_name}")
            if "." not in ref:
                raise WorkflowError(f"reference {ref!r} must have the form step.output")
            source, output = ref.split(".", 1)
            refs.append(Reference(input_name, _string(source, "reference step"),
                                  _string(output, "reference output")))
        raw_policy = _object(item.get("policy", {}), f"step {step_id}.policy")
        retries = raw_policy.get("retries", 0)
        timeout = raw_policy.get("timeout_seconds")
        if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
            raise WorkflowError(f"step {step_id}.policy.retries must be a non-negative integer")
        if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
            raise WorkflowError(f"step {step_id}.policy.timeout_seconds must be positive")
        steps.append(Step(step_id, step_inputs, step_outputs, tuple(refs),
                          ExecutionPolicy(retries, float(timeout) if timeout is not None else None)))
    if len({item.name for item in workflow_inputs}) != len(workflow_inputs):
        raise WorkflowError("workflow input names must be unique")
    return Workflow(name, workflow_inputs, tuple(steps))
