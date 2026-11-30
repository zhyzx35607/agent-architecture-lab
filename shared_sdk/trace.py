"""Versioned interchange format for the local demos and replay viewer."""

import json
from pathlib import Path

ARCHITECTURES = (
    "01-stategraph-agent",
    "02-agent-handoff-runtime",
    "03-browser-research-agent",
    "04-safe-coding-agent",
    "05-multi-agent-debate",
    "06-mcts-tree-search-agent",
    "07-hierarchical-memory-agent",
    "08-event-driven-swarm-bus",
)
MAX_BYTES = 4 * 1024 * 1024


def validate_trace(trace):
    """Validate the envelope, event order and tree references."""
    if not isinstance(trace, dict) or type(trace.get("version")) is not int or trace["version"] != 1:
        raise ValueError("Expected trace schema version 1")
    if trace.get("architecture") not in ARCHITECTURES:
        raise ValueError("Unknown trace architecture")
    events = trace.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("Expected at least one trace event")
    tree_nodes = set()
    for sequence, event in enumerate(events, 1):
        if not isinstance(event, dict) or type(event.get("sequence")) is not int or event["sequence"] != sequence:
            raise ValueError(f"Invalid event sequence at {sequence}")
        for field in ("kind", "label"):
            if not isinstance(event.get(field), str) or not event[field].strip():
                raise ValueError(f"Invalid event {field} at {sequence}")
        data = event.get("data", {})
        if not isinstance(data, dict):
            raise ValueError(f"Expected event data object at {sequence}")
        if event["kind"] == "tree_node":
            node = data.get("id")
            parent = data.get("parent")
            visits = data.get("visits")
            if (not isinstance(node, str) or not node or node in tree_nodes
                    or (parent is not None and (not isinstance(parent, str) or parent not in tree_nodes))
                    or type(visits) is not int or visits < 0):
                raise ValueError(f"Invalid tree node at {sequence}")
            tree_nodes.add(node)
    try:
        json.dumps(trace, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("Trace contains non-JSON values") from exc
    return trace


def decode_trace(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError("Trace exceeds the replay size limit")
    return validate_trace(json.loads(raw))


def load_trace(path):
    with Path(path).open("rb") as handle:
        return decode_trace(handle.read(MAX_BYTES + 1))


def write_trace(path, architecture, events):
    trace = validate_trace({
        "version": 1,
        "architecture": architecture,
        "events": [{**event, "sequence": number} for number, event in enumerate(events, 1)],
    })
    raw = (json.dumps(trace, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ValueError("Trace exceeds the replay size limit")
    Path(path).write_bytes(raw)


def export_demo_trace(architecture, events):
    """Parse the optional flag used by the original four standalone demos."""
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    if args.trace:
        write_trace(args.trace, architecture, events)
