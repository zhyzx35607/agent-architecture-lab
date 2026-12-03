"""Compare reference and POR searches over the included protocol fixtures."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from .explorer import explore
from .model import load_model
from .replay import replay, witness_record


MODEL_DIRECTORY = Path(__file__).with_name("models")
EXPECTED = {
    "double_spend_tool_budget": "COUNTEREXAMPLE",
    "inverted_lock_ordering": "COUNTEREXAMPLE",
    "duplicate_external_action_dispatch": "COUNTEREXAMPLE",
    "corrected_protocol": "SAFE",
}
EXPECTED_WITNESS_KIND = {
    "double_spend_tool_budget": "invariant",
    "inverted_lock_ordering": "deadlock",
    "duplicate_external_action_dispatch": "invariant",
    "corrected_protocol": None,
}


def _fixture_names(argument: str) -> tuple[str, ...]:
    if argument == "all":
        return tuple(EXPECTED)
    names = tuple(name.strip() for name in argument.split(",") if name.strip())
    unknown = sorted(set(names) - EXPECTED.keys())
    if not names or unknown:
        raise ValueError(f"unknown fixture(s): {', '.join(unknown) or argument}")
    return names


def _search_record(model: Any, result: Any, replay_counterexamples: bool) -> dict[str, Any]:
    witness = None
    if result.witness is not None:
        witness = witness_record(model, result.witness)
        replay(model, result.witness)
    elif replay_counterexamples and result.complete and result.status == "COUNTEREXAMPLE":
        raise AssertionError(f"{model.name} returned COUNTEREXAMPLE without a witness")
    return {
        "verdict": result.status,
        "complete": result.complete,
        "explored_states": result.explored_states,
        "witness": witness,
    }


def compare(fixtures: str, max_states: int, replay_counterexamples: bool) -> dict[str, Any]:
    summaries = []
    failures = []
    for fixture in _fixture_names(fixtures):
        model = load_model(MODEL_DIRECTORY / f"{fixture}.json")
        reference = explore(model, max_states=max_states, por=False)
        reduced = explore(model, max_states=max_states, por=True)
        if reference.status != reduced.status or reference.complete != reduced.complete:
            failures.append(f"{fixture}: reference and reduced verdicts differ")
        if not reference.complete and reference.status != "UNKNOWN":
            failures.append(f"{fixture}: bounded reference search failed to report UNKNOWN")
        if not reduced.complete and reduced.status != "UNKNOWN":
            failures.append(f"{fixture}: bounded reduced search failed to report UNKNOWN")
        if reference.complete and reference.status != EXPECTED[fixture]:
            failures.append(
                f"{fixture}: expected {EXPECTED[fixture]}, got {reference.status}"
            )
        if reduced.complete and reduced.status != EXPECTED[fixture]:
            failures.append(f"{fixture}: POR expected {EXPECTED[fixture]}, got {reduced.status}")
        expected_kind = EXPECTED_WITNESS_KIND[fixture]
        for mode, result in (("reference", reference), ("reduced", reduced)):
            if result.complete:
                actual_kind = result.witness.kind if result.witness is not None else None
                if actual_kind != expected_kind:
                    failures.append(
                        f"{fixture}: {mode} expected witness kind {expected_kind!r}, "
                        f"got {actual_kind!r}"
                    )
        if replay_counterexamples and reference.complete and EXPECTED[fixture] == "COUNTEREXAMPLE":
            if reference.witness is None or reduced.witness is None:
                failures.append(f"{fixture}: a complete counterexample search omitted its witness")

        summaries.append({
            "fixture": fixture,
            "expected": EXPECTED[fixture],
            "reference": _search_record(model, reference, replay_counterexamples),
            "reduced": _search_record(model, reduced, replay_counterexamples),
        })

    probe_model = load_model(MODEL_DIRECTORY / "corrected_protocol.json")
    bounded_probes = []
    for por in (False, True):
        bounded = explore(probe_model, max_states=1, por=por)
        bounded_probes.append({
            "mode": "por" if por else "reference",
            "verdict": bounded.status,
            "complete": bounded.complete,
            "explored_states": bounded.explored_states,
        })
        if bounded.status != "UNKNOWN" or bounded.complete:
            failures.append(f"{bounded_probes[-1]['mode']}: state limit did not yield UNKNOWN")

    return {
        "fixtures": summaries,
        "resource_bound_probes": bounded_probes,
        "max_states": max_states,
        "replay_counterexamples": replay_counterexamples,
        "failures": failures,
        "passed": not failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", default="all", help="all or comma-separated fixture names")
    parser.add_argument("--max-states", type=int, default=100_000)
    parser.add_argument("--replay-counterexamples", action="store_true")
    args = parser.parse_args(argv)
    if args.max_states < 1:
        parser.error("--max-states must be positive")
    try:
        summary = compare(args.fixtures, args.max_states, args.replay_counterexamples)
    except Exception as exc:
        print(f"comparison failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
