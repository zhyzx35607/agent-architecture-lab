"""Deterministic budget-aware execution and JSONL scenario replay."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Iterable, Mapping, TextIO

from planner.engine import Action, Atom, Goal, Plan, Planner, PlanningError, State


class ActionStatus(str, Enum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class ExecutionRecord:
    sequence: int
    action: str
    status: ActionStatus
    dependencies: tuple[str, ...] = ()
    completed_dependencies: tuple[str, ...] = ()
    observed_cost: tuple[tuple[str, float], ...] = ()
    message: str = ""

    def to_json(self) -> dict[str, object]:
        return {"type": "action", "sequence": self.sequence, "action": self.action,
                "status": self.status.value, "dependencies": list(self.dependencies),
                "completed_dependencies": list(self.completed_dependencies),
                "observed_cost": dict(self.observed_cost), "message": self.message}


@dataclass(frozen=True)
class ExecutionResult:
    records: tuple[ExecutionRecord, ...]
    state: State
    remaining_budget: tuple[tuple[str, float], ...]
    plan: Plan
    replans: tuple[dict[str, object], ...]


class ExecutionError(ValueError):
    """Invalid schedule or unrecoverable execution outcome."""


class Scheduler:
    """Schedules dependency-ready plan actions under budget and parallel limits."""

    def __init__(self, actions: Iterable[Action], dependencies: Mapping[str, Iterable[str]],
                 parallelism: int, budget: Mapping[str, float]):
        self.actions = {action.name: action for action in actions}
        self.dependencies = {name: tuple(sorted(set(parents))) for name, parents in dependencies.items()}
        self.parallelism = parallelism
        self.budget = dict(budget)
        if parallelism < 1 or any(value < 0 for value in self.budget.values()):
            raise ValueError("parallelism and budgets must be non-negative, and parallelism positive")
        for name, parents in self.dependencies.items():
            if name not in self.actions or any(parent not in self.actions for parent in parents):
                raise ValueError("dependencies must refer to known actions")

    def run(self, plan: Plan, initial: State, outcomes: Mapping[str, Mapping[str, object]] | None = None,
            planner: Planner | None = None, goal: Goal | None = None) -> ExecutionResult:
        outcomes = outcomes or {}
        dependencies = {name: set(self.dependencies.get(name, ())) for name in self.actions}
        earlier_actions: list[Action] = []
        for action in plan.actions:
            for precondition in action.preconditions - initial.facts:
                producer = next((prior.name for prior in reversed(earlier_actions)
                                 if precondition in prior.add_effects), None)
                if producer is not None:
                    dependencies[action.name].add(producer)
            earlier_actions.append(action)
        dependencies = {name: tuple(sorted(parents)) for name, parents in dependencies.items()}
        included = {action.name for action in plan.actions}
        if any(parent not in included for name in included for parent in dependencies.get(name, ())):
            raise ExecutionError("plan omits a prerequisite action")
        pending = list(dict.fromkeys(action.name for action in plan.actions))
        statuses = {name: ActionStatus.PENDING for name in pending}
        running: set[str] = set()
        completed: set[str] = set()
        failed: set[str] = set()
        budget = dict(self.budget)
        state = initial
        records: list[ExecutionRecord] = []
        replans: list[dict[str, object]] = []

        def record(name: str, status: ActionStatus, costs: Mapping[str, float] | None = None,
                   message: str = "") -> None:
            records.append(ExecutionRecord(len(records), name, status, dependencies.get(name, ()),
                                           tuple(sorted(set(dependencies.get(name, ())) & completed)),
                                           tuple(sorted((costs or {}).items())), message))

        while pending or running:
            for name in pending:
                if any(parent in failed or statuses.get(parent) == ActionStatus.BLOCKED
                       for parent in dependencies.get(name, ())):
                    statuses[name] = ActionStatus.BLOCKED
                    failed.add(name)
                    record(name, ActionStatus.BLOCKED, message="prerequisite failed")
                elif statuses[name] == ActionStatus.PENDING and all(
                        parent in completed for parent in dependencies.get(name, ())):
                    statuses[name] = ActionStatus.READY
                    record(name, ActionStatus.READY)
            pending = [name for name in pending if statuses[name] not in (ActionStatus.BLOCKED,)]
            ready = [name for name in pending if statuses[name] == ActionStatus.READY]
            while ready and len(running) < self.parallelism:
                name = ready.pop(0)
                action = self.actions[name]
                if not action.applicable(state):
                    statuses[name] = ActionStatus.FAILED
                    failed.add(name)
                    record(name, ActionStatus.FAILED, message="planner preconditions or resources unavailable")
                    pending.remove(name)
                    continue
                if any(budget.get(resource, 0) < amount for resource, amount in action.costs):
                    # Wait for concurrent reservations to settle, then report infeasibility if still short.
                    if not running:
                        raise ExecutionError(f"insufficient budget to start {name}")
                    continue
                for resource, amount in action.costs:
                    budget[resource] = budget.get(resource, 0) - amount
                statuses[name] = ActionStatus.RUNNING
                running.add(name)
                record(name, ActionStatus.RUNNING)

            # This deterministic backend consumes the next started action's supplied result.
            if not running:
                blocked = [name for name in pending if statuses[name] == ActionStatus.PENDING]
                if blocked:
                    raise ExecutionError(f"unresolvable dependencies for {blocked[0]}")
                break
            name = min(running)
            running.remove(name)
            action = self.actions[name]
            outcome = outcomes.get(name, {})
            success = bool(outcome.get("success", True))
            observed = {str(key): float(value) for key, value in
                        dict(outcome.get("cost", dict(action.costs))).items()}
            if any(value < 0 for value in observed.values()):
                raise ExecutionError("observed costs must be non-negative")
            settled_budget = dict(budget)
            for resource, amount in action.costs:
                settled_budget[resource] = settled_budget.get(resource, 0) + amount
            if any(settled_budget.get(resource, 0) < amount for resource, amount in observed.items()):
                success = False
                reason = "observed cost exceeds remaining budget"
            else:
                reason = str(outcome.get("message", ""))
            budget = settled_budget
            for resource, amount in observed.items():
                budget[resource] = budget.get(resource, 0) - amount
            if success:
                state = action.apply(state)
                # Correct resource balance for a cost differing from prediction.
                resources = state.resource_map()
                for resource, predicted in action.costs:
                    resources[resource] += predicted
                for resource, actual in observed.items():
                    resources[resource] = resources.get(resource, 0) - actual
                state = State.create(state.facts, resources)
                completed.add(name)
                statuses[name] = ActionStatus.SUCCEEDED
                record(name, ActionStatus.SUCCEEDED, observed, reason)
            else:
                resources = state.resource_map()
                for resource, amount in observed.items():
                    resources[resource] = resources.get(resource, 0) - amount
                state = State.create(state.facts, resources)
                failed.add(name)
                statuses[name] = ActionStatus.FAILED
                record(name, ActionStatus.FAILED, observed, reason or "action failed")
                state = State.create(state.facts | {Atom("action_failed", name)}, state.resource_map())
                if planner is not None and goal is not None:
                    try:
                        remaining = Planner((item for item in planner.actions
                                             if item.name not in completed and item.name not in failed),
                                            planner.max_expansions, planner.cost_function)
                        revised = remaining.plan(state, goal)
                        replans.append({"status": "planned", "actions": [item.name for item in revised.actions]})
                    except PlanningError as error:
                        replans.append({"status": "infeasible", "diagnostics": error.diagnostics})
            pending.remove(name)
        return ExecutionResult(tuple(records), state, tuple(sorted(budget.items())), plan,
                               tuple(replans))


def _atom(data: Mapping[str, object]) -> Atom:
    return Atom(str(data["predicate"]), data.get("value", True))  # type: ignore[arg-type]


def run_scenario(scenario: Mapping[str, object]) -> list[dict[str, object]]:
    actions = [Action.create(str(item["name"]), [_atom(atom) for atom in item.get("preconditions", [])],
                             [_atom(atom) for atom in item.get("effects", [])],
                             costs=item.get("costs", {})) for item in scenario["actions"]]  # type: ignore[index,union-attr]
    initial_data = scenario.get("initial", {})
    initial = State.create([_atom(atom) for atom in initial_data.get("facts", [])],
                           initial_data.get("budget", {}))  # type: ignore[union-attr,arg-type]
    goal_data = scenario.get("goal", [])
    goal = Goal(frozenset(_atom(atom) for atom in goal_data))  # type: ignore[arg-type]
    plan = Planner(actions).plan(initial, goal)
    scheduler = Scheduler(actions, scenario.get("dependencies", {}),
                          int(scenario.get("parallelism", 1)), initial.resource_map())  # type: ignore[arg-type]
    result = scheduler.run(plan, initial, scenario.get("outcomes", {}), Planner(actions), goal)  # type: ignore[arg-type]
    events = [record.to_json() for record in result.records]
    events.extend({"type": "replan", "sequence": len(events) + index, **item}
                  for index, item in enumerate(result.replans))
    events.append({"type": "summary", "completed": sorted(
        record.action for record in result.records if record.status == ActionStatus.SUCCEEDED),
        "remaining_budget": dict(result.remaining_budget), "final_facts": [
            {"predicate": atom.predicate, "value": atom.value} for atom in sorted(result.state.facts)]})
    return events


def replay_jsonl(source: TextIO, destination: TextIO) -> None:
    for line_number, line in enumerate(source, 1):
        if not line.strip():
            continue
        try:
            scenario = json.loads(line)
            for event in run_scenario(scenario):
                destination.write(json.dumps(event, sort_keys=True) + "\n")
        except (KeyError, TypeError, ValueError, PlanningError) as error:
            destination.write(json.dumps({"type": "error", "line": line_number,
                                          "message": str(error)}, sort_keys=True) + "\n")


def replay_file(source: Path, destination: Path) -> None:
    with source.open(encoding="utf-8") as input_stream, destination.open("w", encoding="utf-8") as output_stream:
        replay_jsonl(input_stream, output_stream)
