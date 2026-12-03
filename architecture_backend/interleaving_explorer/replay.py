"""Validation and serialization for explicit-state counterexample paths."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .model import (
    Model,
    State,
    Transition,
    apply_transition,
    enabled_transitions,
    invariant_violations,
    is_terminal,
    state_hash,
)


class ReplayError(ValueError):
    """A witness contains an action that cannot execute from its prefix."""


@dataclass(frozen=True)
class ReplayResult:
    states: tuple[State, ...]
    violated_invariants: tuple[tuple[int, tuple[str, ...]], ...]
    terminal: bool
    final_classification: str | None
    live_agents: tuple[str, ...]


def replay(model: Model, witness: Any) -> ReplayResult:
    """Execute a search witness from the initial state and validate each step."""

    transitions: Iterable[Transition] = getattr(witness, "transitions", witness)
    state = model.initial_state()
    states = [state]
    violations = []

    names = invariant_violations(model, state)
    if names:
        violations.append((0, names))

    for index, transition in enumerate(transitions, start=1):
        if transition not in enabled_transitions(model, state):
            raise ReplayError(
                f"transition {transition!r} at step {index} is not enabled from "
                f"state {state_hash(state)}"
            )
        state = apply_transition(model, state, transition)
        states.append(state)
        names = invariant_violations(model, state)
        if names:
            violations.append((index, names))

    recorded_states = getattr(witness, "states", None)
    if recorded_states is not None and tuple(states) != tuple(recorded_states):
        raise ReplayError("recorded witness states do not match replayed transitions")

    terminal = is_terminal(model, state)
    enabled = enabled_transitions(model, state)
    pcs = state.program_counters()
    live_agents = tuple(
        agent.name for agent in model.agents if pcs[agent.name] < len(agent.actions)
    )
    classification = None
    if not enabled:
        classification = "successful_termination" if terminal else "blocked_live_agents"

    expected_kind = getattr(witness, "kind", None)
    if expected_kind == "invariant" and not violations:
        raise ReplayError("invariant witness has no false invariant on replay")
    if expected_kind == "invariant":
        observed_names = {name for _, names in violations for name in names}
        if not set(getattr(witness, "violated_invariants", ())) <= observed_names:
            raise ReplayError("witness names an invariant that is not false on replay")
    if expected_kind == "deadlock" and classification != "blocked_live_agents":
        raise ReplayError("deadlock witness does not end with blocked live agents")
    return ReplayResult(
        states=tuple(states),
        violated_invariants=tuple(violations),
        terminal=terminal,
        final_classification=classification,
        live_agents=live_agents,
    )


def state_record(model: Model, state: State) -> dict[str, Any]:
    """Return a JSON-compatible state record with a stable digest."""

    return {
        "hash": state_hash(state),
        "variables": state.variables(),
        "program_counters": state.program_counters(),
        "lock_owners": state.lock_owners(),
        "terminal": is_terminal(model, state),
    }


def witness_record(model: Model, witness: Any) -> dict[str, Any]:
    """Return a JSON-compatible witness and independently replay it."""

    result = replay(model, witness)
    transitions = tuple(witness.transitions)
    steps = []
    for index, transition in enumerate(transitions):
        action = model.agent(transition.agent).actions[transition.action_index]
        steps.append({
            "step": index + 1,
            "agent": transition.agent,
            "action_index": transition.action_index,
            "action": action.name,
        })
    return {
        "kind": witness.kind,
        "steps": steps,
        "states": [state_record(model, state) for state in result.states],
        "violated_invariants": [
            {"after_step": index, "names": list(names)}
            for index, names in result.violated_invariants
        ],
        "final_classification": result.final_classification,
        "live_agents": list(result.live_agents),
        "replayable": True,
    }
