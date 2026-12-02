"""Static validation and canonical execution graph generation."""

from __future__ import annotations

import heapq
from dataclasses import asdict
from typing import Any

from .model import Step, Workflow


class CompilationError(ValueError):
    def __init__(self, diagnostics: list[dict[str, str]]):
        self.diagnostics = diagnostics
        super().__init__("workflow compilation failed")


def _diagnostic(code: str, step: str, message: str, **details: str) -> dict[str, str]:
    return {"code": code, "step": step, "message": message, **details}


def compile_workflow(workflow: Workflow) -> dict[str, Any]:
    """Validate dataflow and return a stable, topologically ordered plan."""
    diagnostics: list[dict[str, str]] = []
    steps = {step.id: step for step in workflow.steps}
    workflow_inputs = {item.name: item for item in workflow.inputs}
    edges: dict[str, set[str]] = {step.id: set() for step in workflow.steps}
    indegree = {step.id: 0 for step in workflow.steps}
    workflow_bound: set[str] = set()
    for step in workflow.steps:
        contracts = {item.name: item for item in step.inputs}
        refs = {}
        for ref in step.references:
            if ref.input in refs:
                diagnostics.append(_diagnostic("duplicate_binding", step.id,
                                               f"input {ref.input!r} is bound more than once"))
            refs[ref.input] = ref
            if ref.input not in contracts:
                diagnostics.append(_diagnostic("unknown_input", step.id,
                                               f"binding targets undeclared input {ref.input!r}"))
                continue
            if ref.step == "$workflow":
                source = workflow_inputs.get(ref.output)
                source_type = source.type if source else None
                if source is not None:
                    workflow_bound.add(step.id)
            else:
                producer = steps.get(ref.step)
                if producer is None:
                    diagnostics.append(_diagnostic("missing_dependency", step.id,
                                                   f"referenced step {ref.step!r} does not exist",
                                                   dependency=ref.step))
                    continue
                output = next((out for out in producer.outputs if out.name == ref.output), None)
                source_type = output.type if output else None
                if output is None:
                    diagnostics.append(_diagnostic("missing_output", step.id,
                                                   f"step {ref.step!r} has no output {ref.output!r}",
                                                   dependency=ref.step, output=ref.output))
                elif ref.step != step.id:
                    if step.id not in edges[ref.step]:
                        edges[ref.step].add(step.id)
                        indegree[step.id] += 1
            if source_type is not None and source_type != contracts[ref.input].type:
                diagnostics.append(_diagnostic("incompatible_type", step.id,
                                               f"input {ref.input!r} expects {contracts[ref.input].type!r}, got {source_type!r}",
                                               input=ref.input, expected=contracts[ref.input].type,
                                               actual=source_type))
        for contract in step.inputs:
            if contract.required and contract.name not in refs:
                diagnostics.append(_diagnostic("missing_input", step.id,
                                               f"required input {contract.name!r} has no binding",
                                               input=contract.name))
    ready = [step_id for step_id, degree in indegree.items() if degree == 0]
    heapq.heapify(ready)
    ordered = []
    while ready:
        step_id = heapq.heappop(ready)
        ordered.append(step_id)
        for consumer in sorted(edges[step_id]):
            indegree[consumer] -= 1
            if indegree[consumer] == 0:
                heapq.heappush(ready, consumer)
    cyclic = sorted(set(steps) - set(ordered))
    if cyclic:
        diagnostics.append(_diagnostic("cycle", ",".join(cyclic),
                                       "workflow contains a dependency cycle"))
    roots = workflow_bound | {
        step.id for step in workflow.steps
        if not step.inputs and not any(step.id in targets for targets in edges.values())
    }
    reachable = set()
    pending = list(sorted(roots))
    while pending:
        step_id = pending.pop()
        if step_id in reachable:
            continue
        reachable.add(step_id)
        pending.extend(sorted(edges[step_id] - reachable))
    unreachable = sorted(set(steps) - reachable)
    if unreachable:
        diagnostics.append(_diagnostic("unreachable_step", ",".join(unreachable),
                                       "steps are not reachable from an execution root"))
    if diagnostics:
        diagnostics.sort(key=lambda item: (item["code"], item["step"], item["message"]))
        raise CompilationError(diagnostics)
    return {
        "workflow": workflow.name,
        "inputs": [asdict(item) for item in sorted(workflow.inputs, key=lambda item: item.name)],
        "steps": [_step_plan(steps[step_id]) for step_id in ordered],
        "order": ordered,
    }


def _step_plan(step: Step) -> dict[str, Any]:
    return {
        "id": step.id,
        "inputs": [asdict(item) for item in sorted(step.inputs, key=lambda item: item.name)],
        "outputs": [asdict(item) for item in sorted(step.outputs, key=lambda item: item.name)],
        "with": {ref.input: f"{ref.step}.{ref.output}" for ref in sorted(step.references, key=lambda ref: ref.input)},
        "policy": asdict(step.policy),
    }
