"""Finite-domain protocol models and their atomic transition semantics.

The JSON language deliberately keeps expressions and updates small enough to
inspect. Variables contain JSON scalar values from an explicit finite domain.
An agent executes its action list in order, unless an action is marked
``terminal``. Locks are non-reentrant and may only be released by their owner.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
from typing import Any


class ModelError(ValueError):
    """A malformed model or an action that violates its finite-domain schema."""


class _BlockedAction(Exception):
    """An action whose lock precondition is false in the current state."""


@dataclass(frozen=True)
class Variable:
    name: str
    domain: tuple[Any, ...]
    initial: Any


@dataclass(frozen=True)
class Effect:
    op: str
    target: str
    value: Any = None


@dataclass(frozen=True)
class Action:
    index: int
    name: str
    guard: Any
    effects: tuple[Effect, ...]
    terminal: bool = False


@dataclass(frozen=True)
class Agent:
    name: str
    actions: tuple[Action, ...]


@dataclass(frozen=True)
class Invariant:
    name: str
    expr: Any


@dataclass(frozen=True)
class State:
    """An immutable protocol state in model declaration order."""

    values: tuple[tuple[str, Any], ...]
    pcs: tuple[tuple[str, int], ...]
    locks: tuple[tuple[str, str | None], ...]

    def variables(self) -> dict[str, Any]:
        return dict(self.values)

    def program_counters(self) -> dict[str, int]:
        return dict(self.pcs)

    def lock_owners(self) -> dict[str, str | None]:
        return dict(self.locks)


@dataclass(frozen=True)
class Transition:
    agent: str
    action_index: int

    @property
    def key(self) -> tuple[str, int]:
        return self.agent, self.action_index


@dataclass(frozen=True)
class Model:
    name: str
    variables: tuple[Variable, ...]
    agents: tuple[Agent, ...]
    locks: tuple[str, ...]
    invariants: tuple[Invariant, ...]

    def initial_state(self) -> State:
        return State(
            tuple((variable.name, variable.initial) for variable in self.variables),
            tuple((agent.name, 0) for agent in self.agents),
            tuple((lock, None) for lock in self.locks),
        )

    def agent(self, name: str) -> Agent:
        for agent in self.agents:
            if agent.name == name:
                return agent
        raise ModelError(f"unknown agent {name!r}")


_BINARY_COMPARISONS = {"eq", "ne", "lt", "le", "gt", "ge"}


def _scalar(value: Any, where: str) -> None:
    if value is not None and type(value) not in (str, int, float, bool):
        raise ModelError(f"{where} must be a JSON scalar")
    if type(value) is float and not math.isfinite(value):
        raise ModelError(f"{where} must be finite")


def _typed_value(value: Any) -> tuple[str, Any]:
    """Keep booleans distinct from integers in domains and canonical keys."""
    if type(value) is float and value == 0:
        value = 0.0
    return type(value).__name__, value


def _validate_expr(expr: Any, variables: set[str], where: str) -> None:
    if expr is None or type(expr) in (str, int, float, bool):
        return
    if not isinstance(expr, Mapping) or len(expr) != 1:
        raise ModelError(f"{where} must be a scalar or a single-operator expression")
    operator, operand = next(iter(expr.items()))
    if operator == "var":
        if not isinstance(operand, str) or operand not in variables:
            raise ModelError(f"{where} references unknown variable {operand!r}")
        return
    if operator in _BINARY_COMPARISONS:
        if not isinstance(operand, (list, tuple)) or len(operand) != 2:
            raise ModelError(f"{where}.{operator} must contain two expressions")
        for index, child in enumerate(operand):
            _validate_expr(child, variables, f"{where}.{operator}[{index}]")
        return
    if operator in ("and", "or"):
        if not isinstance(operand, (list, tuple)):
            raise ModelError(f"{where}.{operator} must be a list of expressions")
        for index, child in enumerate(operand):
            _validate_expr(child, variables, f"{where}.{operator}[{index}]")
        return
    if operator == "not":
        _validate_expr(operand, variables, f"{where}.not")
        return
    if operator == "in":
        if (not isinstance(operand, (list, tuple)) or len(operand) != 2
                or not isinstance(operand[1], (list, tuple))):
            raise ModelError(f"{where}.in must be [expression, [choices...]]")
        _validate_expr(operand[0], variables, f"{where}.in[0]")
        for index, child in enumerate(operand[1]):
            _validate_expr(child, variables, f"{where}.in[1][{index}]")
        return
    raise ModelError(f"{where} uses unsupported expression operator {operator!r}")


def _expr_reads(expr: Any) -> set[str]:
    if not isinstance(expr, Mapping):
        return set()
    operator, operand = next(iter(expr.items()))
    if operator == "var":
        return {operand}
    if operator in _BINARY_COMPARISONS or operator in ("and", "or"):
        children = operand
        reads: set[str] = set()
        for child in children:
            reads.update(_expr_reads(child))
        return reads
    if operator == "not":
        return _expr_reads(operand)
    if operator == "in":
        reads = _expr_reads(operand[0])
        for choice in operand[1]:
            reads.update(_expr_reads(choice))
        return reads
    return set()


def eval_expr(expr: Any, state: State) -> Any:
    """Evaluate a validated expression against a state."""
    if not isinstance(expr, Mapping):
        return expr
    operator, operand = next(iter(expr.items()))
    values = state.variables()
    if operator == "var":
        return values[operand]
    if operator == "and":
        return all(_require_bool(eval_expr(child, state), "and operand") for child in operand)
    if operator == "or":
        return any(_require_bool(eval_expr(child, state), "or operand") for child in operand)
    if operator == "not":
        return not _require_bool(eval_expr(operand, state), "not operand")
    if operator == "in":
        needle = eval_expr(operand[0], state)
        choices = [eval_expr(choice, state) for choice in operand[1]]
        return any(_typed_value(needle) == _typed_value(choice) for choice in choices)
    left, right = (eval_expr(child, state) for child in operand)
    if operator == "eq":
        return _typed_value(left) == _typed_value(right)
    if operator == "ne":
        return _typed_value(left) != _typed_value(right)
    try:
        if operator == "lt":
            return left < right
        if operator == "le":
            return left <= right
        if operator == "gt":
            return left > right
        if operator == "ge":
            return left >= right
    except TypeError as exc:
        raise ModelError(f"cannot compare {left!r} and {right!r} with {operator}") from exc
    raise ModelError(f"unsupported expression operator {operator!r}")


def _require_bool(value: Any, where: str) -> bool:
    if type(value) is not bool:
        raise ModelError(f"{where} must evaluate to a boolean, got {value!r}")
    return value


def _check_fields(record: Mapping[str, Any], required: set[str], optional: set[str], where: str) -> None:
    missing = required - record.keys()
    extra = record.keys() - required - optional
    if missing:
        raise ModelError(f"{where} is missing fields {sorted(missing)}")
    if extra:
        raise ModelError(f"{where} has unknown fields {sorted(extra)}")


def parse_model(source: Mapping[str, Any]) -> Model:
    """Parse a decoded JSON object into a validated finite-state model."""
    if not isinstance(source, Mapping):
        raise ModelError("model root must be a JSON object")
    _check_fields(source, {"variables", "agents"}, {"name", "locks", "invariants"}, "model")
    name = source.get("name", "unnamed")
    if not isinstance(name, str) or not name:
        raise ModelError("model.name must be a non-empty string")

    raw_variables = source["variables"]
    if not isinstance(raw_variables, (list, tuple)):
        raise ModelError("model.variables must be a list")
    variables: list[Variable] = []
    variable_names: set[str] = set()
    for index, raw in enumerate(raw_variables):
        where = f"variables[{index}]"
        if not isinstance(raw, Mapping):
            raise ModelError(f"{where} must be an object")
        _check_fields(raw, {"name", "domain", "initial"}, set(), where)
        var_name = raw["name"]
        if not isinstance(var_name, str) or not var_name:
            raise ModelError(f"{where}.name must be a non-empty string")
        if var_name in variable_names:
            raise ModelError(f"duplicate variable {var_name!r}")
        variable_names.add(var_name)
        domain = raw["domain"]
        if not isinstance(domain, (list, tuple)) or not domain:
            raise ModelError(f"{where}.domain must be a non-empty list")
        checked_domain = []
        domain_keys = set()
        for value in domain:
            _scalar(value, f"{where}.domain value")
            key = _typed_value(value)
            if key in domain_keys:
                raise ModelError(f"{where}.domain contains duplicate value {value!r}")
            domain_keys.add(key)
            checked_domain.append(value)
        initial = raw["initial"]
        _scalar(initial, f"{where}.initial")
        if _typed_value(initial) not in domain_keys:
            raise ModelError(f"{where}.initial {initial!r} is outside its domain")
        variables.append(Variable(var_name, tuple(checked_domain), initial))

    raw_locks = source.get("locks", [])
    if not isinstance(raw_locks, (list, tuple)):
        raise ModelError("model.locks must be a list")
    locks: list[str] = []
    for index, lock in enumerate(raw_locks):
        if not isinstance(lock, str) or not lock:
            raise ModelError(f"locks[{index}] must be a non-empty string")
        if lock in locks:
            raise ModelError(f"duplicate lock {lock!r}")
        locks.append(lock)
    lock_names = set(locks)

    raw_agents = source["agents"]
    if not isinstance(raw_agents, (list, tuple)) or not raw_agents:
        raise ModelError("model.agents must be a non-empty list")
    agents: list[Agent] = []
    agent_names: set[str] = set()
    for agent_index, raw_agent in enumerate(raw_agents):
        where = f"agents[{agent_index}]"
        if not isinstance(raw_agent, Mapping):
            raise ModelError(f"{where} must be an object")
        _check_fields(raw_agent, {"name", "actions"}, set(), where)
        agent_name = raw_agent["name"]
        if not isinstance(agent_name, str) or not agent_name:
            raise ModelError(f"{where}.name must be a non-empty string")
        if agent_name in agent_names:
            raise ModelError(f"duplicate agent {agent_name!r}")
        agent_names.add(agent_name)
        raw_actions = raw_agent["actions"]
        if not isinstance(raw_actions, (list, tuple)):
            raise ModelError(f"{where}.actions must be a list")
        actions: list[Action] = []
        for action_index, raw_action in enumerate(raw_actions):
            action_where = f"{where}.actions[{action_index}]"
            if not isinstance(raw_action, Mapping):
                raise ModelError(f"{action_where} must be an object")
            _check_fields(raw_action, set(), {"name", "guard", "effects", "terminal"}, action_where)
            action_name = raw_action.get("name", f"{agent_name}:{action_index}")
            if not isinstance(action_name, str) or not action_name:
                raise ModelError(f"{action_where}.name must be a non-empty string")
            guard = raw_action.get("guard", True)
            _validate_expr(guard, variable_names, f"{action_where}.guard")
            effects = raw_action.get("effects", [])
            if not isinstance(effects, (list, tuple)):
                raise ModelError(f"{action_where}.effects must be a list")
            parsed_effects: list[Effect] = []
            for effect_index, raw_effect in enumerate(effects):
                effect_where = f"{action_where}.effects[{effect_index}]"
                if not isinstance(raw_effect, Mapping):
                    raise ModelError(f"{effect_where} must be an object")
                op = raw_effect.get("op")
                if op in ("set", "add"):
                    _check_fields(raw_effect, {"op", "var", "value"}, set(), effect_where)
                    target = raw_effect["var"]
                    if not isinstance(target, str) or target not in variable_names:
                        raise ModelError(f"{effect_where} references unknown variable {target!r}")
                    value = raw_effect["value"]
                    if op == "add" and type(value) not in (int, float) and not isinstance(value, Mapping):
                        raise ModelError(f"{effect_where}.value for add must be numeric or an expression")
                    if isinstance(value, Mapping):
                        _validate_expr(value, variable_names, f"{effect_where}.value")
                    else:
                        _scalar(value, f"{effect_where}.value")
                    parsed_effects.append(Effect(op, target, value))
                elif op in ("acquire", "release"):
                    _check_fields(raw_effect, {"op", "lock"}, set(), effect_where)
                    target = raw_effect["lock"]
                    if not isinstance(target, str) or target not in lock_names:
                        raise ModelError(f"{effect_where} references unknown lock {target!r}")
                    parsed_effects.append(Effect(op, target))
                else:
                    raise ModelError(f"{effect_where}.op must be set, add, acquire, or release")
            terminal = raw_action.get("terminal", False)
            if type(terminal) is not bool:
                raise ModelError(f"{action_where}.terminal must be boolean")
            actions.append(Action(action_index, action_name, guard, tuple(parsed_effects), terminal))
        agents.append(Agent(agent_name, tuple(actions)))

    raw_invariants = source.get("invariants", [])
    if not isinstance(raw_invariants, (list, tuple)):
        raise ModelError("model.invariants must be a list")
    invariants: list[Invariant] = []
    invariant_names: set[str] = set()
    for index, raw_invariant in enumerate(raw_invariants):
        where = f"invariants[{index}]"
        if not isinstance(raw_invariant, Mapping):
            raise ModelError(f"{where} must be an object")
        _check_fields(raw_invariant, {"name", "expr"}, set(), where)
        invariant_name = raw_invariant["name"]
        if not isinstance(invariant_name, str) or not invariant_name:
            raise ModelError(f"{where}.name must be a non-empty string")
        if invariant_name in invariant_names:
            raise ModelError(f"duplicate invariant {invariant_name!r}")
        invariant_names.add(invariant_name)
        expr = raw_invariant["expr"]
        _validate_expr(expr, variable_names, f"{where}.expr")
        invariants.append(Invariant(invariant_name, expr))

    return Model(name, tuple(variables), tuple(agents), tuple(locks), tuple(invariants))


def load_model(path_or_mapping: str | Path | Mapping[str, Any]) -> Model:
    """Load a model from a JSON path or an already-decoded mapping."""
    if isinstance(path_or_mapping, Mapping):
        return parse_model(path_or_mapping)
    try:
        with Path(path_or_mapping).open("r", encoding="utf-8") as stream:
            source = json.load(stream)
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelError(f"could not load model {path_or_mapping!s}: {exc}") from exc
    return parse_model(source)


def _state_with(
    state: State,
    values: Mapping[str, Any] | None = None,
    pcs: Mapping[str, int] | None = None,
    locks: Mapping[str, str | None] | None = None,
) -> State:
    return State(
        tuple(sorted((values if values is not None else state.variables()).items())),
        tuple(sorted((pcs if pcs is not None else state.program_counters()).items())),
        tuple(sorted((locks if locks is not None else state.lock_owners()).items())),
    )


def _apply_effects(model: Model, state: State, transition: Transition) -> State:
    agent = model.agent(transition.agent)
    pcs = state.program_counters()
    current_index = pcs[agent.name]
    if current_index != transition.action_index or current_index >= len(agent.actions):
        raise ModelError(f"stale transition {transition.key!r} in state")
    action = agent.actions[current_index]
    values = state.variables()
    locks = state.lock_owners()
    variable_domains = {variable.name: variable.domain for variable in model.variables}

    for effect in action.effects:
        if effect.op == "set":
            new_value = eval_expr(effect.value, _state_with(state, values=values, locks=locks))
            if _typed_value(new_value) not in {_typed_value(value) for value in variable_domains[effect.target]}:
                raise ModelError(
                    f"action {action.name!r} assigns out-of-domain value {new_value!r} "
                    f"to variable {effect.target!r}"
                )
            values[effect.target] = new_value
        elif effect.op == "add":
            delta = eval_expr(effect.value, _state_with(state, values=values, locks=locks))
            current = values[effect.target]
            if type(current) not in (int, float) or type(delta) not in (int, float):
                raise ModelError(f"action {action.name!r} adds non-numeric values")
            new_value = current + delta
            if _typed_value(new_value) not in {_typed_value(value) for value in variable_domains[effect.target]}:
                raise ModelError(
                    f"action {action.name!r} produces out-of-domain value {new_value!r} "
                    f"for variable {effect.target!r}"
                )
            values[effect.target] = new_value
        elif effect.op == "acquire":
            if locks[effect.target] is not None:
                raise _BlockedAction
            locks[effect.target] = agent.name
        elif effect.op == "release":
            if locks[effect.target] != agent.name:
                raise _BlockedAction
            locks[effect.target] = None

    pcs[agent.name] = len(agent.actions) if action.terminal else current_index + 1
    return _state_with(state, values, pcs, locks)


def enabled_transitions(model: Model, state: State) -> tuple[Transition, ...]:
    """Return currently enabled actions in deterministic agent declaration order."""
    pcs = state.program_counters()
    transitions = []
    for agent in model.agents:
        action_index = pcs[agent.name]
        if action_index >= len(agent.actions):
            continue
        action = agent.actions[action_index]
        if not _require_bool(eval_expr(action.guard, state), f"guard for {action.name!r}"):
            continue
        transition = Transition(agent.name, action_index)
        try:
            _apply_effects(model, state, transition)
        except _BlockedAction:
            continue
        transitions.append(transition)
    return tuple(transitions)


def apply_transition(model: Model, state: State, transition: Transition) -> State:
    """Atomically execute a transition that is enabled in ``state``."""
    pcs = state.program_counters()
    agent = model.agent(transition.agent)
    if pcs[agent.name] != transition.action_index or transition.action_index >= len(agent.actions):
        raise ModelError(f"stale transition {transition.key!r} in state")
    action = agent.actions[transition.action_index]
    if not _require_bool(eval_expr(action.guard, state), f"guard for {action.name!r}"):
        raise ModelError(f"transition {transition.key!r} is guard-disabled")
    try:
        return _apply_effects(model, state, transition)
    except _BlockedAction as exc:
        raise ModelError(f"transition {transition.key!r} is blocked by lock ownership") from exc


def invariant_violations(model: Model, state: State) -> tuple[str, ...]:
    """Return names of safety invariants false in ``state``."""
    return tuple(
        invariant.name
        for invariant in model.invariants
        if not _require_bool(eval_expr(invariant.expr, state), f"invariant {invariant.name!r}")
    )


def is_terminal(model: Model, state: State) -> bool:
    pcs = state.program_counters()
    return all(pcs[agent.name] >= len(agent.actions) for agent in model.agents)


def state_key(state: State) -> tuple[Any, ...]:
    """Return a hashable canonical key, with bools kept distinct from integers."""
    return (
        tuple((name, *_typed_value(value)) for name, value in sorted(state.values)),
        tuple(sorted(state.pcs)),
        tuple(sorted(state.locks)),
    )


def state_hash(state: State) -> str:
    """Return a stable SHA-256 digest of the canonical state representation."""
    canonical = {
        "values": [[name, *_typed_value(value)] for name, value in sorted(state.values)],
        "pcs": [[name, pc] for name, pc in sorted(state.pcs)],
        "locks": [[name, owner] for name, owner in sorted(state.locks)],
    }
    encoded = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def action_footprint(model: Model, transition: Transition) -> tuple[frozenset[str], frozenset[str]]:
    """Return conservative ``(reads, writes)`` resources for one action.

    Program counters, guards, update source expressions and lock ownership are
    included. A pair is independent only if neither writes a resource read or
    written by the other, as checked by the explorer.
    """
    agent = model.agent(transition.agent)
    if transition.action_index < 0 or transition.action_index >= len(agent.actions):
        raise ModelError(f"unknown action index {transition.action_index} for {agent.name!r}")
    action = agent.actions[transition.action_index]
    reads = {f"pc:{agent.name}"}
    writes = {f"pc:{agent.name}"}
    reads.update(f"var:{name}" for name in _expr_reads(action.guard))
    for effect in action.effects:
        if effect.op == "set":
            writes.add(f"var:{effect.target}")
            reads.update(f"var:{name}" for name in _expr_reads(effect.value))
        elif effect.op == "add":
            reads.add(f"var:{effect.target}")
            writes.add(f"var:{effect.target}")
            reads.update(f"var:{name}" for name in _expr_reads(effect.value))
        else:
            reads.add(f"lock:{effect.target}")
            writes.add(f"lock:{effect.target}")
    return frozenset(reads), frozenset(writes)
