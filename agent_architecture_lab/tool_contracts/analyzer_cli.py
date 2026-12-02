"""Analyze a JSON tool-contract bundle and emit deterministic diagnostics."""

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from ..analyzer import SchemaError, analyze_bundle


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="JSON contract bundle")
    args = parser.parse_args(argv)
    try:
        bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
        if not isinstance(bundle, dict):
            raise SchemaError("bundle must be a JSON object")
        result = analyze_bundle(bundle)
        print(result.dumps())
        return 0 if result.verdict == "compatible" else 1
    except (OSError, json.JSONDecodeError, SchemaError) as error:
        print(json.dumps({"verdict": "invalid", "diagnostics": [], "error": str(error)},
                         sort_keys=True, separators=(",", ":")))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
