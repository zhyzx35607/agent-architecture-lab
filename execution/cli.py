"""Replay JSONL execution scenarios to JSONL action and replan traces."""

import argparse
import sys

from .core import replay_jsonl


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", nargs="?", help="JSONL scenarios, or stdin when omitted")
    args = parser.parse_args()
    if args.scenario:
        with open(args.scenario, encoding="utf-8") as source:
            replay_jsonl(source, sys.stdout)
    else:
        replay_jsonl(sys.stdin, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
