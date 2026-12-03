"""Deterministic generated-model checks for the interpreter and explorer."""

from __future__ import annotations

import argparse
import json
import random
import sys
from typing import Any

from .explorer import explore
from .model import parse_model, state_hash, state_key
from .replay import replay


def _generated_model(generator: random.Random, index: int) -> dict[str, Any]:
    variable_count = generator.randint(1, 3)
    variables = [
        {"name": f"v{number}", "domain": [0, 1], "initial": generator.randint(0, 1)}
        for number in range(variable_count)
    ]
    agents = []
    for agent_number in range(generator.randint(1, 3)):
        actions = []
        for action_number in range(generator.randint(1, 3)):
            guard_variable = f"v{generator.randrange(variable_count)}"
            guard_choice = generator.randrange(3)
            guard: Any = True
            if guard_choice == 1:
                guard = {"eq": [{"var": guard_variable}, generator.randint(0, 1)]}
            elif guard_choice == 2:
                guard = {"ne": [{"var": guard_variable}, generator.randint(0, 1)]}

            effects = []
            if generator.random() < 0.8:
                effects.append({
                    "op": "set",
                    "var": f"v{generator.randrange(variable_count)}",
                    "value": generator.randint(0, 1),
                })
            if generator.random() < 0.1:
                effects.append({"op": "acquire", "lock": "gate"})
            elif generator.random() < 0.1:
                effects.append({"op": "release", "lock": "gate"})
            actions.append({
                "name": f"agent{agent_number}:action{action_number}",
                "guard": guard,
                "effects": effects,
            })
        agents.append({"name": f"agent{agent_number}", "actions": actions})

    invariants = []
    for invariant_number in range(generator.randint(0, 2)):
        invariants.append({
            "name": f"property{invariant_number}",
            "expr": {
                "eq": [
                    {"var": f"v{generator.randrange(variable_count)}"},
                    generator.randint(0, 1),
                ]
            },
        })
    return {
        "name": f"generated-{index}",
        "variables": variables,
        "locks": ["gate"] if any(
            effect["op"] in ("acquire", "release")
            for agent in agents for action in agent["actions"] for effect in action["effects"]
        ) else [],
        "agents": agents,
        "invariants": invariants,
    }


def verify(seed: int, models: int) -> dict[str, Any]:
    generator = random.Random(seed)
    verdict_counts = {"SAFE": 0, "COUNTEREXAMPLE": 0, "UNKNOWN": 0}
    explored_reference = 0
    explored_reduced = 0
    replayed_witnesses = 0
    for index in range(models):
        model = parse_model(_generated_model(generator, index))
        initial = model.initial_state()
        if state_key(initial) != state_key(model.initial_state()):
            raise AssertionError(f"generated model {index} has a nondeterministic state key")
        if state_hash(initial) != state_hash(model.initial_state()):
            raise AssertionError(f"generated model {index} has a nondeterministic state hash")

        reference = explore(model, max_states=20_000, por=False)
        reduced = explore(model, max_states=20_000, por=True)
        if reference.status != reduced.status or reference.complete != reduced.complete:
            raise AssertionError(
                f"generated model {index} disagrees between reference "
                f"({reference.status}, complete={reference.complete}) and reduced "
                f"({reduced.status}, complete={reduced.complete})"
            )
        verdict_counts[reference.status] += 1
        explored_reference += reference.explored_states
        explored_reduced += reduced.explored_states
        for result in (reference, reduced):
            if result.witness is not None:
                replay(model, result.witness)
                replayed_witnesses += 1
        if reference.complete is False and reference.status != "UNKNOWN":
            raise AssertionError(f"generated model {index} hid a resource-bounded verdict")

    return {
        "seed": seed,
        "models": models,
        "verdicts": verdict_counts,
        "explored_states_reference": explored_reference,
        "explored_states_reduced": explored_reduced,
        "replayed_witnesses": replayed_witnesses,
        "passed": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=233)
    parser.add_argument("--models", type=int, default=1000)
    args = parser.parse_args(argv)
    if args.models < 1:
        parser.error("--models must be positive")
    try:
        summary = verify(args.seed, args.models)
    except Exception as exc:
        print(f"verification failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
