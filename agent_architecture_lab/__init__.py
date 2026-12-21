"""Agent architecture components and static tool-contract analysis."""

from .architecture_compare import (
    compare_architecture_configs,
    compare_architectures,
    render_architecture_comparison_markdown,
    render_architecture_comparison_terminal,
)
from .analyzer import Analysis, Diagnostic, analyze_bundle

__all__ = [
    "Analysis",
    "Diagnostic",
    "analyze_bundle",
    "compare_architecture_configs",
    "compare_architectures",
    "render_architecture_comparison_markdown",
    "render_architecture_comparison_terminal",
]
