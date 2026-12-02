"""Deterministic directional compatibility checks for tool JSON Schemas.

Supported schema keywords are ``type``, ``properties``, ``required``,
``items``, ``enum``, and ``additionalProperties``. Types are object, array,
string, integer, number, boolean, and null. References and composition are
reported as unsupported instead of being guessed at.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from collections.abc import Mapping
from typing import Any


SUPPORTED = {"type", "properties", "required", "items", "enum", "additionalProperties"}
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}


@dataclass(frozen=True)
class Schema:
    types: frozenset[str]
    properties: tuple[tuple[str, "Schema"], ...] = ()
    required: frozenset[str] = frozenset()
    items: "Schema | None" = None
    enum: tuple[Any, ...] | None = None
    additional_properties: bool = True

    @property
    def property_map(self) -> dict[str, "Schema"]:
        return dict(self.properties)


@dataclass(frozen=True)
class Diagnostic:
    tool: str
    edge: str
    path: str
    classification: str
    message: str

    def to_json(self) -> dict[str, str]:
        return {"tool": self.tool, "edge": self.edge, "path": self.path,
                "classification": self.classification, "message": self.message}


@dataclass(frozen=True)
class Analysis:
    verdict: str
    diagnostics: tuple[Diagnostic, ...]

    def to_json(self) -> dict[str, Any]:
        return {"verdict": self.verdict,
                "diagnostics": [diagnostic.to_json() for diagnostic in self.diagnostics]}

    def dumps(self) -> str:
        return json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"))


class SchemaError(ValueError):
    """Invalid schema value or construct outside the documented subset."""


def normalize_schema(raw: Any, path: str = "$") -> Schema:
    if not isinstance(raw, Mapping):
        raise SchemaError(f"{path}: schema must be an object")
    unsupported = sorted(set(raw) - SUPPORTED)
    if unsupported:
        raise SchemaError(f"{path}: unsupported keyword(s): {', '.join(unsupported)}")
    raw_type = raw.get("type")
    if isinstance(raw_type, str):
        types = frozenset({raw_type})
    elif isinstance(raw_type, list) and raw_type and all(isinstance(item, str) for item in raw_type):
        types = frozenset(raw_type)
    else:
        raise SchemaError(f"{path}.type: expected a type name or non-empty type array")
    if types - TYPES:
        raise SchemaError(f"{path}.type: unsupported type(s): {', '.join(sorted(types - TYPES))}")
    properties_raw = raw.get("properties", {})
    if not isinstance(properties_raw, Mapping) or any(not isinstance(key, str) for key in properties_raw):
        raise SchemaError(f"{path}.properties: expected an object")
    properties = tuple((key, normalize_schema(value, f"{path}.properties.{key}"))
                       for key, value in sorted(properties_raw.items()))
    required_raw = raw.get("required", [])
    if not isinstance(required_raw, list) or any(not isinstance(key, str) for key in required_raw):
        raise SchemaError(f"{path}.required: expected an array of property names")
    required = frozenset(required_raw)
    if required - dict(properties).keys():
        raise SchemaError(f"{path}.required: names must be declared in properties")
    items = normalize_schema(raw["items"], f"{path}.items") if "items" in raw else None
    if "array" in types and items is None:
        raise SchemaError(f"{path}.items: required for array schemas")
    enum_raw = raw.get("enum")
    if enum_raw is not None and (not isinstance(enum_raw, list) or not enum_raw):
        raise SchemaError(f"{path}.enum: expected a non-empty array")
    additional = raw.get("additionalProperties", True)
    if not isinstance(additional, bool):
        raise SchemaError(f"{path}.additionalProperties: only boolean values are supported")
    return Schema(types, properties, required, items,
                  tuple(enum_raw) if enum_raw is not None else None, additional)


def _enum_values(schema: Schema) -> tuple[Any, ...] | None:
    return schema.enum


def _compare(expected: Schema, actual: Schema, tool: str, edge: str, path: str,
             diagnostics: list[Diagnostic], check_required: bool = True) -> None:
    """Check that values promised by actual satisfy expected's consumer contract."""
    if not actual.types <= expected.types:
        diagnostics.append(Diagnostic(tool, edge, path, "unsafe_widening",
                                      f"actual types {sorted(actual.types)} exceed expected {sorted(expected.types)}"))
        common = actual.types & expected.types
    else:
        common = actual.types
    if not common:
        return
    expected_enum, actual_enum = _enum_values(expected), _enum_values(actual)
    if expected_enum is not None:
        if actual_enum is None or not set(actual_enum) <= set(expected_enum):
            diagnostics.append(Diagnostic(tool, edge, path + ".enum", "unsafe_widening",
                                          "actual enum values are not contained in the expected enum domain"))
    elif actual_enum is not None:
        diagnostics.append(Diagnostic(tool, edge, path + ".enum", "safe_narrowing",
                                      "actual enum restricts the expected value domain"))
    if "object" in common:
        expected_props, actual_props = expected.property_map, actual.property_map
        if check_required:
            for name in sorted(expected.required - actual.required):
                diagnostics.append(Diagnostic(tool, edge, f"{path}.required.{name}", "unsafe_widening",
                                              "actual contract does not guarantee a required property"))
        for name in sorted(expected_props.keys() & actual_props.keys()):
            _compare(expected_props[name], actual_props[name], tool, edge,
                     f"{path}.properties.{name}", diagnostics, check_required)
        for name in sorted(actual_props.keys() - expected_props.keys()):
            if not expected.additional_properties:
                diagnostics.append(Diagnostic(tool, edge, f"{path}.properties.{name}", "unsafe_widening",
                                              "actual contract may supply a property rejected by expected contract"))
        if actual.additional_properties and not expected.additional_properties:
            diagnostics.append(Diagnostic(tool, edge, path + ".additionalProperties", "unsafe_widening",
                                          "actual contract permits undeclared properties"))
        elif expected.additional_properties and not actual.additional_properties:
            diagnostics.append(Diagnostic(tool, edge, path + ".additionalProperties", "safe_narrowing",
                                          "actual contract rejects undeclared properties"))
    if "array" in common and expected.items is not None and actual.items is not None:
        _compare(expected.items, actual.items, tool, edge, path + ".items", diagnostics, check_required)


def _compare_arguments(consumer: Schema, calls: Schema, tool: str, edge: str,
                       path: str, diagnostics: list[Diagnostic]) -> None:
    """Validate planner calls against consumer acceptance constraints."""
    if not calls.types <= consumer.types:
        diagnostics.append(Diagnostic(tool, edge, path, "unsafe_widening",
                                      f"planner types {sorted(calls.types)} exceed accepted types {sorted(consumer.types)}"))
    if consumer.enum is not None and (calls.enum is None or not set(calls.enum) <= set(consumer.enum)):
        diagnostics.append(Diagnostic(tool, edge, path + ".enum", "unsafe_widening",
                                      "planner enum values are not contained in the accepted enum domain"))
    if "object" in calls.types & consumer.types:
        consumer_props, call_props = consumer.property_map, calls.property_map
        for name in sorted(calls.required - consumer.required):
            diagnostics.append(Diagnostic(tool, edge, f"{path}.required.{name}", "unsafe_widening",
                                          "planner call may omit a property required by the consumer"))
        for name in sorted(call_props.keys() - consumer_props.keys()):
            if not consumer.additional_properties:
                diagnostics.append(Diagnostic(tool, edge, f"{path}.properties.{name}", "unsafe_widening",
                                              "planner may supply a property rejected by the consumer"))
        for name in sorted(call_props.keys() & consumer_props.keys()):
            _compare(consumer_props[name], call_props[name], tool, edge,
                     f"{path}.properties.{name}", diagnostics)
    if "array" in calls.types & consumer.types and calls.items and consumer.items:
        _compare(consumer.items, calls.items, tool, edge, path + ".items", diagnostics)


def _schema(node: Mapping[str, Any], name: str) -> Schema:
    if name not in node:
        raise SchemaError(f"missing {name} schema")
    return normalize_schema(node[name], f"{name}")


def analyze_bundle(bundle: Mapping[str, Any]) -> Analysis:
    """Analyze ``tools`` entries with planner, provider, and executor schemas.

    ``arguments`` flow planner -> provider -> executor. ``result`` flows
    executor -> provider -> planner. A missing declaration is diagnosed.
    """
    diagnostics: list[Diagnostic] = []
    tools = bundle.get("tools")
    if not isinstance(tools, list):
        raise SchemaError("bundle.tools: expected an array")
    for entry in tools:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("name"), str):
            raise SchemaError("each tool requires a string name")
        name = entry["name"]
        contracts = entry.get("contracts")
        if not isinstance(contracts, Mapping):
            raise SchemaError(f"{name}: contracts must be an object")
        parsed: dict[str, dict[str, Schema]] = {}
        for role in ("planner", "provider", "executor"):
            raw = contracts.get(role)
            if not isinstance(raw, Mapping):
                diagnostics.append(Diagnostic(name, role, "$", "unsupported",
                                              f"missing {role} contract"))
                continue
            parsed[role] = {}
            for kind in ("arguments", "result"):
                try:
                    parsed[role][kind] = _schema(raw, kind)
                except SchemaError as error:
                    diagnostics.append(Diagnostic(name, role, "$", "unsupported", str(error)))
        for source, target in (("planner", "provider"), ("provider", "executor")):
            if source in parsed and target in parsed:
                if "arguments" in parsed[source] and "arguments" in parsed[target]:
                    _compare_arguments(parsed[target]["arguments"], parsed[source]["arguments"], name,
                                       f"{source}->{target}:arguments", "$.arguments", diagnostics)
        for source, target in (("executor", "provider"), ("provider", "planner")):
            if source in parsed and target in parsed and "result" in parsed[source] and "result" in parsed[target]:
                _compare(parsed[target]["result"], parsed[source]["result"], name,
                         f"{source}->{target}:result", "$.result", diagnostics)
    diagnostics.sort(key=lambda item: (item.tool, item.edge, item.path, item.classification, item.message))
    verdict = "incompatible" if any(item.classification in {"unsafe_widening", "unsupported"}
                                    for item in diagnostics) else "compatible"
    return Analysis(verdict, tuple(diagnostics))
