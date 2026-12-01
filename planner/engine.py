"""Bounded best-first planning and incremental replanning."""

from __future__ import annotations

import heapq
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from itertools import count


@dataclass(frozen=True, order=True)
class Atom:
    predicate: str
    value: str | int | float | bool | None = True

    def __post_init__(self) -> None:
        if not self.predicate:
            raise ValueError("predicate must be a non-empty string")


@dataclass(frozen=True)
class State:
    facts: frozenset[Atom]
    resources: tuple[tuple[str, float], ...] = ()

    @classmethod
    def create(cls, facts: Iterable[Atom], resources: Mapping[str, float] | None = None) -> State:
        normalized = tuple(sorted((resources or {}).items()))
        if any(not name or amount < 0 for name, amount in normalized):
            raise ValueError("resource names and capacities must be non-empty and non-negative")
        return cls(frozenset(facts), normalized)

    def resource_map(self) -> dict[str, float]:
        return dict(self.resources)


@dataclass(frozen=True)
class Goal:
    all_of: frozenset[Atom]
    any_of: tuple[frozenset[Atom], ...] = ()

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

    @classmethod
    def create(cls, name: str, preconditions: Iterable[Atom], add_effects: Iterable[Atom],
               delete_effects: Iterable[Atom] = (), costs: Mapping[str, float] | None = None) -> Action:
        if not name:
            raise ValueError("action name must be non-empty")
        normalized = tuple(sorted((costs or {}).items()))
        if any(not resource or amount < 0 for resource, amount in normalized):
            raise ValueError("resource costs must be non-negative")
        return cls(name, frozenset(preconditions), frozenset(add_effects),
                   frozenset(delete_effects), normalized)

    def applicable(self, state: State) -> bool:
        available = state.resource_map()
        return self.preconditions <= state.facts and all(
            available.get(resource, 0) >= amount for resource, amount in self.costs
        )

    def apply(self, state: State) -> State:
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


class PlanningError(Exception):
    def __init__(self, diagnostics: dict[str, object]):
        self.diagnostics = diagnostics
        super().__init__(str(diagnostics.get("message", "planning failed")))


CostFunction = Callable[[Action], float]


class Planner:
    def __init__(self, actions: Iterable[Action], max_expansions: int = 10_000,
                 cost_function: CostFunction | None = None):
        if max_expansions < 1:
            raise ValueError("max_expansions must be positive")
        self.actions = tuple(actions)
        if len({action.name for action in self.actions}) != len(self.actions):
            raise ValueError("action names must be unique")
        self.max_expansions = max_expansions
        self.cost_function = cost_function or (lambda action: 1.0)
        if any(self.cost_function(action) < 0 for action in self.actions):
            raise ValueError("action costs must be non-negative")

    def plan(self, initial: State, goal: Goal) -> Plan:
        if goal.satisfied(initial):
            return Plan((), initial, 0.0, 0)
        serial = count()
        frontier: list[tuple[float, int, float, State, tuple[Action, ...]]] = []
        heapq.heappush(frontier, (0.0, next(serial), 0.0, initial, ()))
        best: dict[State, float] = {initial: 0.0}
        expanded = 0
        blocked_preconditions: set[Atom] = set()
        blocked_resources: set[str] = set()
        while frontier and expanded < self.max_expansions:
            _, _, cost, state, path = heapq.heappop(frontier)
            if cost != best.get(state):
                continue
            if goal.satisfied(state):
                return Plan(path, state, cost, expanded)
            expanded += 1
            for action in self.actions:
                if not action.preconditions <= state.facts:
                    blocked_preconditions.update(action.preconditions - state.facts)
                    continue
                available = state.resource_map()
                unaffordable = {resource for resource, amount in action.costs
                                if available.get(resource, 0) < amount}
                if unaffordable:
                    blocked_resources.update(unaffordable)
                    continue
                next_state = action.apply(state)
                next_cost = cost + self.cost_function(action)
                if next_cost >= best.get(next_state, float("inf")):
                    continue
                best[next_state] = next_cost
                heapq.heappush(frontier, (next_cost, next(serial), next_cost,
                                          next_state, path + (action,)))
        missing = goal.missing(initial)
        reason = "search_limit" if frontier else "unsatisfied_goal"
        raise PlanningError({
            "code": reason,
            "message": "expansion bound reached" if frontier else "no reachable state satisfies the goal",
            "unsatisfied_goals": [atom_to_json(atom) for atom in missing],
            "blocked_preconditions": [atom_to_json(atom) for atom in sorted(blocked_preconditions)],
            "blocked_resources": sorted(blocked_resources),
            "expanded": expanded,
        })


def replan(planner: Planner, initial: State, goal: Goal, previous: Plan,
           completed: int, observations: Iterable[Atom]) -> Plan:
    """Keep the completed prefix, apply observations, and replan the invalidated suffix."""
    if completed < 0 or completed > len(previous.actions):
        raise ValueError("completed count must be within the previous plan")
    observed = frozenset(observations)
    prefix = previous.actions[:completed]
    state = initial
    for action in prefix:
        if not action.applicable(state):
            raise PlanningError({"code": "invalid_completed_prefix", "message": action.name})
        state = action.apply(state)
    observed_predicates = {atom.predicate for atom in observed}
    facts = {atom for atom in state.facts if atom.predicate not in observed_predicates}
    state = State.create(facts | observed, state.resource_map())
    completed_names = {action.name for action in prefix}
    remaining = Planner((action for action in planner.actions if action.name not in completed_names),
                        planner.max_expansions, planner.cost_function)
    suffix = remaining.plan(state, goal)
    return Plan(prefix + suffix.actions, suffix.final_state,
                sum(planner.cost_function(action) for action in prefix) + suffix.cost,
                suffix.expanded)


def atom_to_json(atom: Atom) -> dict[str, object]:
    return {"predicate": atom.predicate, "value": atom.value}
