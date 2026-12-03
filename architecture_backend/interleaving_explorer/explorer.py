"""Bounded explicit-state exploration with a conservative POR reduction.

The model language advances each agent's program counter exactly once per
atomic action. The sum of program counters therefore strictly increases along
every transition, so the state graph is acyclic. This is the cycle proviso for
the ample-set reduction below. A transition is selected as a singleton ample
set only when it is invisible to every invariant and independent of every
action in every other agent's program. The latter check includes currently
disabled actions, preserving enabledness and commutation as guards and locks
change. If any condition is uncertain, the complete enabled set is explored.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

from .model import (
    Model,
    State,
    Transition,
    action_footprint,
    apply_transition,
    enabled_transitions,
    invariant_violations,
    is_terminal,
    state_key,
)


@dataclass(frozen=True)
class Witness:
    """A shortest replayable path to a violation or blocked live state."""

    kind: str
    transitions: tuple[Transition, ...]
    states: tuple[State, ...]
    violated_invariants: tuple[str, ...] = ()
    live_agents: tuple[str, ...] = ()


@dataclass(frozen=True)
class Deadlock:
    """A state with no enabled action, classified by agent termination."""

    state: State
    classification: str
    live_agents: tuple[str, ...]


@dataclass(frozen=True)
class StateClassification:
    """Classification of an explored state with no enabled actions."""

    state: State
    classification: str
    live_agents: tuple[str, ...]


@dataclass(frozen=True)
class SearchResult:
    """Result of a complete or resource-bounded breadth-first search."""

    status: str
    explored_states: int
    complete: bool
    witness: Witness | None
    terminal_states: tuple[State, ...]
    deadlocks: tuple[Deadlock, ...]
    classifications: tuple[StateClassification, ...]
    por: bool
    max_states: int
    transitions_examined: int
    transitions_reduced: int

    @property
    def verdict(self) -> str:
        """Alias used by callers that call the status a verdict."""

        return self.status


def _transition_order(transition: Transition) -> tuple[str, int]:
    return (transition.agent, transition.action_index)


def _all_protocol_transitions(model: Model) -> tuple[Transition, ...]:
    transitions = []
    for agent in model.agents:
        for action_index in range(len(agent.actions)):
            transitions.append(Transition(agent.name, action_index))
    return tuple(sorted(transitions, key=_transition_order))


def _invariant_variables(model: Model) -> frozenset[str]:
    """Return variables observed by invariant expressions."""

    names: set[str] = set()

    def visit(expression: Any) -> None:
        if isinstance(expression, dict):
            variable = expression.get("var")
            if isinstance(variable, str):
                names.add(variable)
            for key, value in expression.items():
                if key != "var":
                    visit(value)
        elif isinstance(expression, (tuple, list)):
            for value in expression:
                visit(value)

    for invariant in model.invariants:
        visit(invariant.expr)
    return frozenset(names)


def _independent(model: Model, first: Transition, second: Transition) -> bool:
    first_reads, first_writes = action_footprint(model, first)
    second_reads, second_writes = action_footprint(model, second)
    return not (
        first_writes & (second_reads | second_writes)
        or second_writes & (first_reads | first_writes)
    )


def _ample_set(
    model: Model,
    enabled: tuple[Transition, ...],
    protocol_transitions: tuple[Transition, ...],
    invariant_variables: frozenset[str],
) -> tuple[Transition, ...]:
    """Choose a safe singleton ample set, or return all enabled transitions.

    Invariant variables form the visible observation set. A candidate that
    writes one of them cannot be postponed across another action without
    potentially hiding a transient invariant violation. Independence is
    checked against all protocol actions, including actions disabled in the
    current state, which is a conservative visibility/enabledness proviso.
    """

    if len(enabled) < 2:
        return enabled

    for candidate in enabled:
        agent = model.agent(candidate.agent)
        action = agent.actions[candidate.action_index]
        if action.terminal or candidate.action_index + 1 == len(agent.actions):
            continue
        _, writes = action_footprint(model, candidate)
        if any(resource in writes for resource in (f"var:{name}" for name in invariant_variables)):
            continue

        other_agent_actions = tuple(
            transition
            for transition in protocol_transitions
            if transition.agent != candidate.agent
        )
        if all(_independent(model, candidate, other) for other in other_agent_actions):
            return (candidate,)

    return enabled


def _live_agents(model: Model, state: State) -> tuple[str, ...]:
    pcs = dict(state.pcs)
    return tuple(
        agent.name
        for agent in model.agents
        if pcs[agent.name] < len(agent.actions)
    )


def _reconstruct(
    final_key: Any,
    predecessors: dict[Any, tuple[Any, Transition] | None],
    states: dict[Any, State],
) -> tuple[tuple[Transition, ...], tuple[State, ...]]:
    reversed_transitions: list[Transition] = []
    reversed_states = [states[final_key]]
    key = final_key
    while predecessors[key] is not None:
        parent_key, transition = predecessors[key]  # type: ignore[misc]
        reversed_transitions.append(transition)
        key = parent_key
        reversed_states.append(states[key])
    return tuple(reversed(reversed_transitions)), tuple(reversed(reversed_states))


def search(model: Model, max_states: int = 100_000, por: bool = False) -> SearchResult:
    """Explore reachable states in deterministic breadth-first order.

    ``max_states`` limits distinct states admitted to the frontier. If an
    unseen successor is omitted at the bound, the result is ``UNKNOWN`` and
    ``complete`` is false. Any witness found before truncation remains attached
    to the result for replay, without turning an incomplete search into a
    complete verdict.
    """

    if isinstance(max_states, bool) or not isinstance(max_states, int) or max_states < 1:
        raise ValueError("max_states must be a positive integer")

    initial = model.initial_state()
    initial_key = state_key(initial)
    queue = deque([initial_key])
    states = {initial_key: initial}
    predecessors: dict[Any, tuple[Any, Transition] | None] = {initial_key: None}
    terminal_states: list[State] = []
    deadlocks: list[Deadlock] = []
    classifications: list[StateClassification] = []
    witness: Witness | None = None
    truncated = False
    transitions_examined = 0
    transitions_reduced = 0
    protocol_transitions = _all_protocol_transitions(model) if por else ()
    invariant_variables = _invariant_variables(model) if por else frozenset()

    while queue:
        current_key = queue.popleft()
        current = states[current_key]
        violations = tuple(invariant_violations(model, current))
        if violations and witness is None:
            path, path_states = _reconstruct(current_key, predecessors, states)
            witness = Witness(
                kind="invariant",
                transitions=path,
                states=path_states,
                violated_invariants=violations,
            )

        if is_terminal(model, current):
            terminal_states.append(current)
            classifications.append(
                StateClassification(current, "successful_termination", ())
            )
            continue

        enabled = tuple(sorted(enabled_transitions(model, current), key=_transition_order))
        if not enabled:
            live_agents = _live_agents(model, current)
            deadlock = Deadlock(
                state=current,
                classification="blocked_live_agents" if live_agents else "successful_termination",
                live_agents=live_agents,
            )
            deadlocks.append(deadlock)
            classifications.append(
                StateClassification(current, deadlock.classification, live_agents)
            )
            if live_agents and witness is None:
                path, path_states = _reconstruct(current_key, predecessors, states)
                witness = Witness(
                    kind="deadlock",
                    transitions=path,
                    states=path_states,
                    live_agents=live_agents,
                )
            continue

        selected = (
            _ample_set(model, enabled, protocol_transitions, invariant_variables)
            if por
            else enabled
        )
        transitions_examined += len(selected)
        transitions_reduced += len(enabled) - len(selected)

        for transition in selected:
            successor = apply_transition(model, current, transition)
            successor_key = state_key(successor)
            if successor_key in states:
                continue
            if len(states) >= max_states:
                truncated = True
                continue
            states[successor_key] = successor
            predecessors[successor_key] = (current_key, transition)
            queue.append(successor_key)

    status = "UNKNOWN" if truncated else "COUNTEREXAMPLE" if witness is not None else "SAFE"
    return SearchResult(
        status=status,
        explored_states=len(states),
        complete=not truncated,
        witness=witness,
        terminal_states=tuple(terminal_states),
        deadlocks=tuple(deadlocks),
        classifications=tuple(classifications),
        por=por,
        max_states=max_states,
        transitions_examined=transitions_examined,
        transitions_reduced=transitions_reduced,
    )


def explore(model: Model, max_states: int = 100_000, por: bool = False) -> SearchResult:
    """Compatibility spelling for callers that prefer an explicit verb."""

    return search(model, max_states=max_states, por=por)


ExplorationResult = SearchResult
