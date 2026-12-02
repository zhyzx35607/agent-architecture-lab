"""Compare versioned tool contract snapshots."""

import argparse
import json
import sys

from .engine import compare, load_contract


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous")
    parser.add_argument("current")
    args = parser.parse_args(argv)
    try:
        report = compare(load_contract(args.previous), load_contract(args.current)).to_dict()
        print(json.dumps(report, sort_keys=True, separators=(",", ":")))
        return {"compatible": 0, "additive": 0, "ambiguous": 1, "breaking": 2}[report["classification"]]
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
        print(json.dumps({"classification": "invalid", "error": str(error)}, sort_keys=True))
        return 3


if __name__ == "__main__":
    sys.exit(main())
