"""Compile a declarative tool plan to normalized JSON without running tools."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .compiler import CompileError, compile_plan

MAX_PLAN_BYTES = 1_048_576


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _load(path: Path | None) -> Any:
    if path:
        with path.open("rb") as stream:
            raw = stream.read(MAX_PLAN_BYTES + 1)
    else:
        raw = sys.stdin.buffer.read(MAX_PLAN_BYTES + 1)
    if len(raw) > MAX_PLAN_BYTES:
        raise ValueError(f"plan exceeds {MAX_PLAN_BYTES} byte limit")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input", nargs="?", type=Path, help="plan JSON file (default: stdin)"
    )
    parser.add_argument(
        "--capability",
        action="append",
        default=[],
        metavar="NAME",
        help="capability available to this execution context (repeatable)",
    )
    args = parser.parse_args(argv)
    try:
        data = _load(args.input)
        if not isinstance(data, dict):
            raise TypeError("plan root must be a JSON object")
        compiled = compile_plan(data, capabilities=args.capability)
        print(
            json.dumps(
                {"ok": True, "plan": compiled.to_dict()},
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return 0
    except CompileError as error:
        diagnostics = error.diagnostics
        print(
            json.dumps(
                {"ok": False, "diagnostics": diagnostics},
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return 2
    except (OSError, UnicodeError, ValueError, TypeError) as error:
        print(
            json.dumps(
                {
                    "ok": False,
                    "diagnostics": {"code": "invalid_input", "message": str(error)},
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
