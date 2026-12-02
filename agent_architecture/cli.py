"""Validate a handoff envelope or compare two JSON Schema versions."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .compatibility import compare_schemas
from .validator import validate_envelope


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate_parser = subparsers.add_parser("validate", help="validate an envelope JSON file")
    validate_parser.add_argument("envelope", type=Path)
    compare_parser = subparsers.add_parser("compare", help="compare old and new JSON Schema files")
    compare_parser.add_argument("old_schema", type=Path)
    compare_parser.add_argument("new_schema", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            diagnostics = validate_envelope(read_json(args.envelope))
        else:
            diagnostics = compare_schemas(read_json(args.old_schema), read_json(args.new_schema))
        result = {"ok": not diagnostics, "diagnostics": [item.as_dict() for item in diagnostics]}
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
        return 0 if not diagnostics else 2
    except (OSError, json.JSONDecodeError) as error:
        print(json.dumps({"ok": False, "diagnostics": [{"code": "invalid_input", "path": "$", "message": str(error)}]}, sort_keys=True, separators=(",", ":")))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
