"""Run the garden debate without a model or network."""

import argparse
from pathlib import Path
import sys

from mock import make_debate


def main() -> None:
    sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    verdict = make_debate().run("How should a community garden stay watered?")
    print(f"Winner: {verdict.winner} after {verdict.rounds} rounds")
    print(verdict.synthesis)
    if args.trace:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from shared_sdk.trace import write_trace

        events = [
            {
                "kind": event["kind"],
                "label": f"Round {event['round']} · {event['actor']} · {event['kind'].replace('_', ' ')}",
                "data": event,
            }
            for event in verdict.events
        ]
        write_trace(args.trace, "05-multi-agent-debate", events)


if __name__ == "__main__":
    main()
