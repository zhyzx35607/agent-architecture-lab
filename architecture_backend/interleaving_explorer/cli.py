"""Command-line interface for exploring and replaying protocol models."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from .explorer import explore
from .model import Model, load_model
from .replay import state_record, witness_record


MODEL_DIRECTORY = Path(__file__).with_name("models")
FIXTURE_NAMES = (
    "double_spend_tool_budget",
    "inverted_lock_ordering",
    "duplicate_external_action_dispatch",
    "corrected_protocol",
)


def model_from_selection(model_path: str | None, fixture: str | None) -> Model:
    if model_path:
        return load_model(model_path)
    if fixture:
        return load_model(MODEL_DIRECTORY / f"{fixture}.json")
    raise ValueError("choose either --model PATH or --fixture NAME")


def report(model: Model, max_states: int, por: bool) -> dict[str, Any]:
    result = explore(model, max_states=max_states, por=por)
    classifications = []
    for classification in getattr(result, "classifications", ()):
        classifications.append({
            "classification": classification.classification,
            "live_agents": list(classification.live_agents),
            "state": state_record(model, classification.state),
        })
    if not classifications:
        classifications.extend(
            {
                "classification": "successful_termination",
                "live_agents": [],
                "state": state_record(model, state),
            }
            for state in result.terminal_states
        )
        classifications.extend(
            {
                "classification": deadlock.classification,
                "live_agents": list(deadlock.live_agents),
                "state": state_record(model, deadlock.state),
            }
            for deadlock in result.deadlocks
        )

    return {
        "model": model.name,
        "verdict": result.status,
        "complete": result.complete,
        "bounds": {"max_states": result.max_states},
        "explored_states": result.explored_states,
        "terminal_states": len(result.terminal_states),
        "blocked_live_states": len(result.deadlocks),
        "classifications": classifications,
        "reduction": {
            "enabled": result.por,
            "transitions_examined": result.transitions_examined,
            "transitions_reduced": result.transitions_reduced,
        },
        "witness": witness_record(model, result.witness) if result.witness else None,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Explore a finite-state multi-agent tool protocol model."
    )
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--model", help="path to a JSON model")
    selection.add_argument("--fixture", choices=FIXTURE_NAMES, help="included JSON model")
    parser.add_argument("--max-states", type=int, default=100_000)
    parser.add_argument("--por", action="store_true", help="enable conservative partial-order reduction")
    parser.add_argument(
        "--replay-counterexample",
        action="store_true",
        help="require a counterexample and replay its recorded transitions",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.max_states < 1:
        parser.error("--max-states must be a positive integer")
    try:
        model = model_from_selection(args.model, args.fixture)
        output = report(model, args.max_states, args.por)
        if args.replay_counterexample and output["witness"] is None:
            parser.error("the selected model has no counterexample to replay")
    except (OSError, ValueError) as exc:
        print(f"interleaving-explorer: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(output, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
