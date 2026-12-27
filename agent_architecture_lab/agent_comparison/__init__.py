"""Run configured agent personas against one shared task."""

from .core import (
    compare_saved_runs,
    export_markdown,
    export_mermaid,
    load_personas,
    run_comparison,
    write_report,
)

__all__ = [
    "compare_saved_runs",
    "export_markdown",
    "export_mermaid",
    "load_personas",
    "run_comparison",
    "write_report",
]
