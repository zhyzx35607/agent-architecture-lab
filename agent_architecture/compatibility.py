"""Schema-version compatibility checks for JSON Schema documents."""

from __future__ import annotations

from typing import Any

from .validator import Diagnostic


def compare_schemas(old: Any, new: Any) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    if not isinstance(old, dict) or not isinstance(new, dict):
        return [Diagnostic("schema_type", "$", "both schemas must be JSON objects")]
    old_props, new_props = old.get("properties", {}), new.get("properties", {})
    old_required, new_required = set(old.get("required", [])), set(new.get("required", []))
    if not isinstance(old_props, dict) or not isinstance(new_props, dict):
        return [Diagnostic("schema_type", "$.properties", "schema properties must be objects")]
    for field in sorted(old_required - new_required):
        diagnostics.append(Diagnostic("breaking_required", f"$.required.{field}", "previously required field became optional"))
    for field in sorted(new_required - old_required):
        diagnostics.append(Diagnostic("breaking_required", f"$.required.{field}", "new required field breaks existing envelopes"))
    for field in sorted(old_props.keys() - new_props.keys()):
        diagnostics.append(Diagnostic("breaking_field", f"$.properties.{field}", "field was removed"))
    for field in sorted(new_props.keys() - old_props.keys()):
        diagnostics.append(Diagnostic("additive_field", f"$.properties.{field}", "optional field was added"))
    for field in sorted(old_props.keys() & new_props.keys()):
        before, after = old_props[field], new_props[field]
        old_enum, new_enum = before.get("enum"), after.get("enum")
        if old_enum is not None or new_enum is not None:
            prior, current = set(old_enum or []), set(new_enum or [])
            if prior - current:
                diagnostics.append(Diagnostic("breaking_enum", f"$.properties.{field}.enum", "one or more existing enum values were removed"))
            if current - prior:
                diagnostics.append(Diagnostic("additive_enum", f"$.properties.{field}.enum", "enum values were added"))
        before_type, after_type = before.get("type"), after.get("type")
        if before_type != after_type and before_type is not None:
            diagnostics.append(Diagnostic("breaking_type", f"$.properties.{field}.type", "field type changed"))
    return sorted(diagnostics)
