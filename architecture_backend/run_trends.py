"""Summarize architecture runs stored in comparison history directories."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from shared_sdk.trace import ARCHITECTURES

_COUNT_METRICS = ("tool_calls", "execution_steps", "event_count", "model_calls")
_METRICS = (*_COUNT_METRICS, "elapsed_ms")


def _timestamp_key(value: object) -> tuple[int, datetime]:
    """Return a UTC ordering key, placing absent or malformed timestamps last."""
    if not isinstance(value, str) or not value.strip():
        return (1, datetime.max.replace(tzinfo=timezone.utc))

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return (1, datetime.max.replace(tzinfo=timezone.utc))

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (0, parsed.astimezone(timezone.utc))


def _metric_value(value: object, metric: str) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    if metric in _COUNT_METRICS and not isinstance(value, int):
        return None
    return value


def _metric_summary(values: list[int | float | None]) -> dict[str, int | float | None]:
    available = [value for value in values if value is not None]
    if not available:
        return {
            "count": 0,
            "total": None,
            "average": None,
            "min": None,
            "max": None,
        }

    total = sum(available)
    return {
        "count": len(available),
        "total": total,
        "average": total / len(available),
        "min": min(available),
        "max": max(available),
    }


def _status_rate(runs: list[dict[str, Any]], field: str, expected: str) -> float | None:
    if not runs:
        return None
    return sum(run[field] == expected for run in runs) / len(runs)


def _parse_filter_time(value: str | datetime | None, name: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        normalized_value = value.strip()
        try:
            parsed = datetime.fromisoformat(normalized_value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{name} must be an ISO-8601 date or datetime") from exc
        if name == "end_time" and normalized_value == parsed.date().isoformat():
            parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
    else:
        raise TypeError(f"{name} must be an ISO-8601 date or datetime")

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def filter_architecture_trends(
    summary: dict[str, Any],
    start_time: str | datetime | None = None,
    end_time: str | datetime | None = None,
) -> dict[str, Any]:
    """Filter a trend summary by inclusive ``recorded_at_utc`` bounds.

    Naive timestamps are interpreted as UTC. Runs without a valid recorded
    timestamp are excluded whenever either time bound is supplied. The input
    summary is left unchanged, and architecture entries remain even when no
    runs match the selected range.
    """
    start = _parse_filter_time(start_time, "start_time")
    end = _parse_filter_time(end_time, "end_time")
    if start is not None and end is not None and start > end:
        raise ValueError("start_time must not be later than end_time")

    has_bounds = start is not None or end is not None
    filtered_architectures = []
    for architecture in summary.get("architectures", []):
        runs = architecture.get("runs", [])
        if has_bounds:
            filtered_runs = []
            for run in runs:
                timestamp_key = _timestamp_key(run.get("recorded_at_utc"))
                if timestamp_key[0] != 0:
                    continue
                recorded_at = timestamp_key[1]
                if start is not None and recorded_at < start:
                    continue
                if end is not None and recorded_at > end:
                    continue
                filtered_runs.append(run)
        else:
            filtered_runs = list(runs)

        filtered_architecture = dict(architecture)
        filtered_architecture.update({
            "run_count": len(filtered_runs),
            "completion_rate": _status_rate(filtered_runs, "completion_status", "已完成"),
            "correctness_rate": _status_rate(filtered_runs, "output_correctness", "正确"),
            "metrics": {
                metric: _metric_summary([run.get(metric) for run in filtered_runs])
                for metric in _METRICS
            },
            "runs": filtered_runs,
        })
        filtered_architectures.append(filtered_architecture)

    filtered_summary = dict(summary)
    filtered_summary["architectures"] = filtered_architectures
    return filtered_summary


def _read_comparison(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as source:
            comparison = json.load(source)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read comparison history file {path}: {exc}") from exc

    if not isinstance(comparison, dict):
        raise TypeError(f"Comparison history file must contain a JSON object: {path}")
    results = comparison.get("results")
    if not isinstance(results, dict):
        raise TypeError(f"Comparison history file has no results object: {path}")
    return comparison


def summarize_architecture_trends(
    history_root: str | Path,
    architecture_id: str | None = None,
) -> dict[str, Any]:
    """Summarize recorded architecture runs and their numeric metrics.

    Each run is read from a ``results`` entry in a recursively discovered
    ``comparison.json`` file. The returned run series is ordered by the
    comparison's ``recorded_at_utc`` value, with missing or malformed dates
    placed after dated runs.
    """
    if architecture_id is not None and architecture_id not in ARCHITECTURES:
        raise ValueError(f"Unknown architecture: {architecture_id!r}")

    root = Path(history_root).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"History directory does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"History root is not a directory: {root}")

    comparison_paths = sorted(root.rglob("comparison.json"))
    collected: dict[str, list[dict[str, Any]]] = {}

    for path in comparison_paths:
        comparison = _read_comparison(path)
        recorded_at = comparison.get("recorded_at_utc")
        if not isinstance(recorded_at, str):
            recorded_at = None
        results = comparison["results"]

        for result_architecture, result in results.items():
            if not isinstance(result_architecture, str) or not isinstance(result, dict):
                continue
            if architecture_id is not None and result_architecture != architecture_id:
                continue

            run: dict[str, Any] = {
                "recorded_at_utc": recorded_at,
                "run_id": (
                    path.parent.relative_to(root).as_posix()
                    if path.parent != root
                    else path.relative_to(root).as_posix()
                ),
                "started_at_utc": (
                    result.get("started_at_utc")
                    if isinstance(result.get("started_at_utc"), str)
                    else None
                ),
                "task": result.get("task") if isinstance(result.get("task"), str) else None,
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
                "comparison_file": path.relative_to(root).as_posix(),
            }
            for metric in _METRICS:
                run[metric] = _metric_value(result.get(metric), metric)

            display_name = result.get("display_name")
            run["display_name"] = display_name if isinstance(display_name, str) else None
            collected.setdefault(result_architecture, []).append(run)

    if architecture_id is not None:
        collected.setdefault(architecture_id, [])

    architectures = []
    for identifier, runs in collected.items():
        runs.sort(key=lambda run: (_timestamp_key(run["recorded_at_utc"]), run["comparison_file"]))
        named_runs = [run for run in runs if run["display_name"]]
        architectures.append({
            "architecture_id": identifier,
            "display_name": named_runs[-1]["display_name"] if named_runs else identifier,
            "run_count": len(runs),
            "completion_rate": _status_rate(runs, "completion_status", "已完成"),
            "correctness_rate": _status_rate(runs, "output_correctness", "正确"),
            "metrics": {
                metric: _metric_summary([run[metric] for run in runs])
                for metric in _METRICS
            },
            "runs": [
                {key: value for key, value in run.items() if key != "display_name"}
                for run in runs
            ],
        })

    architectures.sort(key=lambda item: item["architecture_id"])
    return {
        "history_root": str(root.resolve()),
        "history_file_count": len(comparison_paths),
        "architecture_filter": architecture_id,
        "architectures": architectures,
    }
