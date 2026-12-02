"""Compile a workflow JSON document into a deterministic execution plan."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .compiler import CompilationError, compile_workflow
from .model import WorkflowError, parse_workflow


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", nargs="?", type=Path, help="workflow JSON file, or stdin when omitted")
    args = parser.parse_args(argv)
    try:
        raw = args.workflow.read_text(encoding="utf-8") if args.workflow else sys.stdin.read()
        plan = compile_workflow(parse_workflow(json.loads(raw)))
        print(json.dumps({"ok": True, "plan": plan}, sort_keys=True, separators=(",", ":")))
        return 0
    except CompilationError as error:
        print(json.dumps({"ok": False, "diagnostics": error.diagnostics}, sort_keys=True,
                         separators=(",", ":")))
        return 2
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
        print(json.dumps({"ok": False, "diagnostics": [{"code": "invalid_workflow",
                                                          "message": str(error)}]}, sort_keys=True,
                         separators=(",", ":")))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
