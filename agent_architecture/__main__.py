"""Dispatch handoff validation commands and the capacity simulator CLI."""

import sys

from .capacity_cli import main as capacity_main
from .cli import main as handoff_main


if len(sys.argv) > 1 and sys.argv[1] in {"validate", "compare"}:
    raise SystemExit(handoff_main())
raise SystemExit(capacity_main())
