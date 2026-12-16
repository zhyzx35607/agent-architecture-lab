"""Compare architecture results from two saved comparison runs."""

from __future__ import annotations

import json
import math
from pathlib import Path, PureWindowsPath
from typing import Any

from shared_sdk.trace import ARCHITECTURES

_COUNT_METRICS = frozenset(("tool_calls", "execution_steps", "event_count", "model_calls"))
_METRICS = ("tool_calls", "execution_steps", "event_count", "elapsed_ms", "model_calls")


def _comparison_path(history_root: Path, run_id: str) -> Path:
    if (
        not isinstance(run_id, str)
        or not run_id.strip()
        or "\\" in run_id
        or "\0" in run_id
        or PureWindowsPath(run_id).drive
        or any(part in {"", ".", ".."} for part in run_id.split("/"))
    ):
        raise ValueError(f"Invalid run id: {run_id!r}")

    run_directory = history_root / run_id
    comparison_path = (run_directory / "comparison.json").resolve()
    if not comparison_path.is_relative_to(history_root):
        raise ValueError(f"Run id resolves outside history directory: {run_id!r}")
    if not comparison_path.is_file():
        raise FileNotFoundError(f"Comparison history file not found for run {run_id!r}: {comparison_path}")
    return comparison_path


def _read_comparison(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as source:
            comparison = json.load(source)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read comparison history file {path}: {exc}") from exc

    if not isinstance(comparison, dict):
        raise TypeError(f"Comparison history file must contain a JSON object: {path}")
    if not isinstance(comparison.get("results"), dict):
        raise TypeError(f"Comparison history file has no results object: {path}")
    return comparison


def _metric_value(value: object, metric: str) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    if metric in _COUNT_METRICS and not isinstance(value, int):
        return None
    return value


def _result(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if result is None:
        return None
    return {
        "task": result.get("task") if isinstance(result.get("task"), str) else None,
        "started_at_utc": (
            result.get("started_at_utc")
            if isinstance(result.get("started_at_utc"), str)
            else None
        ),
        "completion_status": (
            result.get("completion_status")
            if isinstance(result.get("completion_status"), str)
            else None
        ),
        "output_correctness": (
            result.get("output_correctness")
            if isinstance(result.get("output_correctness"), str)
            else None
        ),
        "metrics": {
            metric: _metric_value(result.get(metric), metric)
            for metric in _METRICS
        },
    }


def _metadata(run_id: str, comparison: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "recorded_at_utc": (
            comparison.get("recorded_at_utc")
            if isinstance(comparison.get("recorded_at_utc"), str)
            else None
        ),
        "task": comparison.get("task") if isinstance(comparison.get("task"), str) else None,
    }


def compare_architecture_runs(
    history_root: str | Path,
    first_run_id: str,
    second_run_id: str,
    architecture_id: str | None = None,
) -> dict[str, Any]:
    """Compare valid numeric metrics for matching architectures in two runs."""
    if architecture_id is not None and architecture_id not in ARCHITECTURES:
        raise ValueError(f"Unknown architecture: {architecture_id!r}")

    root = Path(history_root).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"History directory does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"History root is not a directory: {root}")

    first_path = _comparison_path(root, first_run_id)
    second_path = _comparison_path(root, second_run_id)
    first_comparison = _read_comparison(first_path)
    second_comparison = _read_comparison(second_path)
    first_results = first_comparison["results"]
    second_results = second_comparison["results"]

    architecture_ids = set(first_results) | set(second_results)
    if architecture_id is not None:
        architecture_ids &= {architecture_id}

    comparisons = []
    for current_architecture_id in sorted(
        identifier for identifier in architecture_ids if isinstance(identifier, str)
    ):
        first_data = first_results.get(current_architecture_id)
        second_data = second_results.get(current_architecture_id)
        first_data = first_data if isinstance(first_data, dict) else None
        second_data = second_data if isinstance(second_data, dict) else None
        first = _result(first_data)
        second = _result(second_data)

        first_display_name = first_data.get("display_name") if first_data else None
        second_display_name = second_data.get("display_name") if second_data else None
        display_name = next(
            (name for name in (first_display_name, second_display_name) if isinstance(name, str) and name),
            current_architecture_id,
        )

        first_metrics = first["metrics"] if first is not None else {}
        second_metrics = second["metrics"] if second is not None else {}
        common_metrics = [
            metric for metric in _METRICS
            if first_metrics.get(metric) is not None and second_metrics.get(metric) is not None
        ]
        comparisons.append({
            "architecture_id": current_architecture_id,
            "display_name": display_name,
            "first": first,
            "second": second,
            "common_metrics": common_metrics,
            "metric_comparisons": {
                metric: {
                    "first": first_metrics[metric],
                    "second": second_metrics[metric],
                    "delta": second_metrics[metric] - first_metrics[metric],
                }
                for metric in common_metrics
            },
            "first_only_metrics": [
                metric for metric in _METRICS
                if first_metrics.get(metric) is not None and second_metrics.get(metric) is None
            ],
            "second_only_metrics": [
                metric for metric in _METRICS
                if first_metrics.get(metric) is None and second_metrics.get(metric) is not None
            ],
        })

    return {
        "history_root": str(root),
        "first": _metadata(first_run_id, first_comparison),
        "second": _metadata(second_run_id, second_comparison),
        "comparisons": comparisons,
    }
