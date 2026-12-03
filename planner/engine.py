"""Typed bounded best-first planning with replay verification."""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from itertools import count


def _number(value: float, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    if value < 0:
        raise ValueError(f"{label} must be non-negative")


@dataclass(frozen=True, order=True)
class Atom:
    predicate: str
    value: str | int | float | bool | None = True

    def __post_init__(self) -> None:
        if not isinstance(self.predicate, str) or not self.predicate.strip():
            raise ValueError("predicate must be a non-empty string")
        if not (self.value is None or isinstance(self.value, (str, int, float, bool))):
            raise ValueError("atom value must be a JSON scalar")
        if isinstance(self.value, float) and not math.isfinite(self.value):
            raise ValueError("atom numeric values must be finite")


@dataclass(frozen=True)
class Budget:
    tokens: float = math.inf
    tool_calls: float = math.inf
    latency: float = math.inf

    def __post_init__(self) -> None:
        for name in ("tokens", "tool_calls", "latency"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or math.isnan(value):
                raise ValueError(f"{name} budget must be non-negative")

    def fits(self, usage: Budget) -> bool:
        return usage.tokens <= self.tokens and usage.tool_calls <= self.tool_calls and usage.latency <= self.latency

    def plus(self, other: Budget) -> Budget:
        return Budget(self.tokens + other.tokens, self.tool_calls + other.tool_calls,
                      self.latency + other.latency)

    def to_dict(self) -> dict[str, float]:
        return {"tokens": self.tokens, "tool_calls": self.tool_calls, "latency": self.latency}


@dataclass(frozen=True)
class State:
    facts: frozenset[Atom]
    resources: tuple[tuple[str, float], ...] = ()

    @classmethod
    def create(cls, facts: Iterable[Atom], resources: Mapping[str, float] | None = None) -> State:
        normalized = tuple(sorted((resources or {}).items()))
        if any(not isinstance(name, str) or not name.strip() for name, _ in normalized):
            raise ValueError("resource names must be non-empty strings")
        for _, amount in normalized:
            _number(amount, "resource capacity")
        atoms = frozenset(facts)
        if any(not isinstance(atom, Atom) for atom in atoms):
            raise ValueError("state facts must be Atom values")
        return cls(atoms, normalized)

    def resource_map(self) -> dict[str, float]:
        return dict(self.resources)


@dataclass(frozen=True)
class Goal:
    all_of: frozenset[Atom]
    any_of: tuple[frozenset[Atom], ...] = ()

    def __post_init__(self) -> None:
        if any(not isinstance(atom, Atom) for atom in self.all_of) or any(
            any(not isinstance(atom, Atom) for atom in group) for group in self.any_of
        ):
            raise ValueError("goal predicates must be Atom values")

    def satisfied(self, state: State) -> bool:
        return self.all_of <= state.facts and all(not group or group & state.facts for group in self.any_of)

    def missing(self, state: State) -> list[Atom]:
        missing = sorted(self.all_of - state.facts)
        missing.extend(min(group - state.facts) for group in self.any_of if group and not group & state.facts)
        return missing


@dataclass(frozen=True)
class Action:
    name: str
    preconditions: frozenset[Atom]
    add_effects: frozenset[Atom]
    delete_effects: frozenset[Atom] = frozenset()
    costs: tuple[tuple[str, float], ...] = ()
    budget_cost: Budget = Budget(0, 0, 0)

    @classmethod
    def create(cls, name: str, preconditions: Iterable[Atom], add_effects: Iterable[Atom],
               delete_effects: Iterable[Atom] = (), costs: Mapping[str, float] | None = None,
               *, tokens: float = 0, tool_calls: float = 0, latency: float = 0) -> Action:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("action name must be non-empty")
        normalized = tuple(sorted((costs or {}).items()))
        for resource, amount in normalized:
            if not isinstance(resource, str) or not resource.strip():
                raise ValueError("resource names must be non-empty strings")
            _number(amount, "resource cost")
        budget = Budget(tokens, tool_calls, latency)
        pre, adds, deletes = frozenset(preconditions), frozenset(add_effects), frozenset(delete_effects)
        if any(not isinstance(atom, Atom) for group in (pre, adds, deletes) for atom in group):
            raise ValueError("action predicates must be Atom values")
        return cls(name, pre, adds, deletes, normalized, budget)

    def applicable(self, state: State) -> bool:
        available = state.resource_map()
        return self.preconditions <= state.facts and all(available.get(resource, 0) >= amount for resource, amount in self.costs)

    def apply(self, state: State) -> State:
        if not self.applicable(state):
            raise ValueError(f"action {self.name!r} is not applicable")
        resources = state.resource_map()
        for resource, amount in self.costs:
            resources[resource] = resources.get(resource, 0) - amount
        return State.create((state.facts - self.delete_effects) | self.add_effects, resources)


@dataclass(frozen=True)
class Plan:
    actions: tuple[Action, ...]
    final_state: State
    cost: float
    expanded: int
    consumption: Budget = Budget(0, 0, 0)


class PlanningError(Exception):
    def __init__(self, diagnostics: dict[str, object]):
        self.diagnostics = diagnostics
        super().__init__(str(diagnostics.get("message", "planning failed")))


CostFunction = Callable[[Action], float]
Heuristic = Callable[[State, Goal], float]


class Planner:
    def __init__(self, actions: Iterable[Action], max_expansions: int = 10_000,
                 cost_function: CostFunction | None = None, *, budget: Budget | None = None,
                 heuristic: Heuristic | None = None):
        if isinstance(max_expansions, bool) or not isinstance(max_expansions, int) or max_expansions < 1:
            raise ValueError("max_expansions must be a positive integer")
        self.actions = tuple(actions)
        if any(not isinstance(action, Action) for action in self.actions):
            raise ValueError("actions must be Action values")
        if len({action.name for action in self.actions}) != len(self.actions):
            raise ValueError("action names must be unique")
        self.max_expansions = max_expansions
        self.cost_function = cost_function or (lambda action: 1.0)
        self.heuristic = heuristic or (lambda state, goal: 0.0)
        self.budget = budget or Budget()
        for action in self.actions:
            cost = self.cost_function(action)
            _number(cost, "search cost")

    def plan(self, initial: State, goal: Goal) -> Plan:
        if goal.satisfied(initial):
            return Plan((), initial, 0.0, 0)
        serial = count()
        frontier: list[tuple[float, int, float, Budget, State, tuple[Action, ...]]] = []
        heapq.heappush(frontier, (self.heuristic(initial, goal), next(serial), 0.0,
                                  Budget(0, 0, 0), initial, ()))
        best: dict[State, float] = {initial: 0.0}
        expanded = 0
        blocked_preconditions: set[Atom] = set()
        blocked_resources: set[str] = set()
        budget_blocked: set[str] = set()
        while frontier and expanded < self.max_expansions:
            _, _, cost, usage, state, path = heapq.heappop(frontier)
            if cost != best.get(state):
                continue
            if goal.satisfied(state):
                return Plan(path, state, cost, expanded, usage)
            expanded += 1
            for action in self.actions:
                if not action.preconditions <= state.facts:
                    blocked_preconditions.update(action.preconditions - state.facts)
                    continue
                available = state.resource_map()
                unaffordable = {resource for resource, amount in action.costs if available.get(resource, 0) < amount}
                if unaffordable:
                    blocked_resources.update(unaffordable)
                    continue
                next_usage = usage.plus(action.budget_cost)
                for dimension in ("tokens", "tool_calls", "latency"):
                    if getattr(next_usage, dimension) > getattr(self.budget, dimension):
                        budget_blocked.add(dimension)
                if not self.budget.fits(next_usage):
                    continue
                next_state = action.apply(state)
                next_cost = cost + self.cost_function(action)
                if next_cost >= best.get(next_state, float("inf")):
                    continue
                best[next_state] = next_cost
                h = self.heuristic(next_state, goal)
                _number(h, "heuristic")
                heapq.heappush(frontier, (next_cost + h, next(serial), next_cost, next_usage,
                                          next_state, path + (action,)))
        missing = goal.missing(initial)
        if frontier:
            reason, message = "search_limit", "expansion bound reached"
        elif budget_blocked:
            reason, message = "budget_exhausted", "no goal plan fits the configured budgets"
        else:
            reason, message = "unsatisfied_goal", "no reachable state satisfies the goal"
        raise PlanningError({
            "code": reason, "message": message,
            "unsatisfied_goals": [atom_to_json(atom) for atom in missing],
            "blocked_preconditions": [atom_to_json(atom) for atom in sorted(blocked_preconditions)],
            "blocked_resources": sorted(blocked_resources), "blocked_budgets": sorted(budget_blocked),
            "expanded": expanded,
        })


def verify_plan(initial: State, goal: Goal, actions: Iterable[Action]) -> dict[str, object]:
    """Replay a plan and report the first transition that cannot be applied."""
    steps = tuple(actions)
    state = initial
    for index, action in enumerate(steps):
        if not action.preconditions <= state.facts:
            missing = sorted(action.preconditions - state.facts)
            return {"valid": False, "step": index, "action": action.name, "reason": "preconditions",
                    "missing": [atom_to_json(atom) for atom in missing]}
        available = state.resource_map()
        unaffordable = sorted(resource for resource, amount in action.costs if available.get(resource, 0) < amount)
        if unaffordable:
            return {"valid": False, "step": index, "action": action.name, "reason": "resources",
                    "missing": unaffordable}
        state = action.apply(state)
    if not goal.satisfied(state):
        return {"valid": False, "step": len(steps), "reason": "goal_unsatisfied",
                "missing": [atom_to_json(atom) for atom in goal.missing(state)]}
    return {"valid": True, "steps": len(steps), "final_state": state}


def replan(planner: Planner, initial: State, goal: Goal, previous: Plan,
           completed: int, observations: Iterable[Atom]) -> Plan:
    """Keep the completed prefix, apply observations, and replan the invalidated suffix."""
    if completed < 0 or completed > len(previous.actions):
        raise ValueError("completed count must be within the previous plan")
    prefix = previous.actions[:completed]
    state = initial
    for action in prefix:
        if not action.applicable(state):
            raise PlanningError({"code": "invalid_completed_prefix", "message": action.name})
        state = action.apply(state)
    observed = frozenset(observations)
    observed_predicates = {atom.predicate for atom in observed}
    facts = {atom for atom in state.facts if atom.predicate not in observed_predicates}
    state = State.create(facts | observed, state.resource_map())
    completed_names = {action.name for action in prefix}
    remaining = Planner((action for action in planner.actions if action.name not in completed_names),
                        planner.max_expansions, planner.cost_function, budget=planner.budget,
                        heuristic=planner.heuristic)
    suffix = remaining.plan(state, goal)
    return Plan(prefix + suffix.actions, suffix.final_state,
                sum(planner.cost_function(action) for action in prefix) + suffix.cost,
                suffix.expanded, suffix.consumption)


def atom_to_json(atom: Atom) -> dict[str, object]:
    return {"predicate": atom.predicate, "value": atom.value}
