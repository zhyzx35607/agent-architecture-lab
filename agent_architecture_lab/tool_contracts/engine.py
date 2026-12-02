"""Normalize tool contracts and analyze compatibility between snapshots."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Contract:
    version: int
    tools: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {"format": "agent-tool-contract", "version": self.version,
                "tools": [dict(tool) for tool in self.tools]}


@dataclass(frozen=True)
class Change:
    classification: str
    path: str
    explanation: str

    def to_dict(self) -> dict[str, str]:
        return {"classification": self.classification, "path": self.path,
                "explanation": self.explanation}


@dataclass(frozen=True)
class Analysis:
    changes: tuple[Change, ...]

    @property
    def classification(self) -> str:
        ranks = {"compatible": 0, "additive": 1, "ambiguous": 2, "breaking": 3}
        return max((change.classification for change in self.changes), key=ranks.get, default="compatible")

    def to_dict(self) -> dict[str, Any]:
        return {"classification": self.classification,
                "changes": [change.to_dict() for change in self.changes]}


def _schema(schema: Any, path: str) -> dict[str, Any]:
    if not isinstance(schema, dict):
        raise ValueError(f"{path} must be a JSON object")
    result = dict(schema)
    properties = result.get("properties", {})
    if not isinstance(properties, dict):
        raise ValueError(f"{path}.properties must be an object")
    result["properties"] = {key: _schema(properties[key], f"{path}.properties.{key}")
                             for key in sorted(properties)}
    required = result.get("required", [])
    if not isinstance(required, list) or any(not isinstance(item, str) for item in required):
        raise ValueError(f"{path}.required must be an array of strings")
    if not set(required) <= set(properties):
        raise ValueError(f"{path}.required refers to an unknown property")
    result["required"] = sorted(set(required))
    if "enum" in result:
        if not isinstance(result["enum"], list):
            raise ValueError(f"{path}.enum must be an array")
        result["enum"] = sorted(result["enum"], key=lambda value: json.dumps(value, sort_keys=True))
    return result


def normalize(data: Any) -> Contract:
    if not isinstance(data, dict) or data.get("format") != "agent-tool-contract" or data.get("version") != 1:
        raise ValueError("expected format agent-tool-contract with version 1")
    tools = data.get("tools")
    if not isinstance(tools, list):
        raise ValueError("tools must be an array")
    normalized = []
    seen = set()
    for item in tools:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            raise ValueError("each tool requires a non-empty name")
        name = item["name"]
        if name in seen:
            raise ValueError(f"duplicate tool name {name}")
        seen.add(name)
        params = _schema(item.get("parameters", {"type": "object"}), f"tools.{name}.parameters")
        result = _schema(item.get("result", {}), f"tools.{name}.result")
        normalized.append({"name": name, "parameters": params, "result": result})
    return Contract(1, tuple(sorted(normalized, key=lambda tool: tool["name"])))


def load_contract(path: str | Path) -> Contract:
    return normalize(json.loads(Path(path).read_text(encoding="utf-8")))


def _compare_schema(old: dict[str, Any], new: dict[str, Any], path: str,
                    result: bool, changes: list[Change]) -> None:
    if old.get("type") != new.get("type") and ("type" in old or "type" in new):
        changes.append(Change("breaking", path + ".type", "schema type changed"))
    if "enum" in old or "enum" in new:
        previous = set(map(repr, old.get("enum", [])))
        current = set(map(repr, new.get("enum", [])))
        if previous != current:
            narrower = bool(previous) and current < previous
            changes.append(Change("breaking" if narrower else "ambiguous", path + ".enum",
                                  "enum narrowed" if narrower else "enum changed"))
    old_props, new_props = old.get("properties", {}), new.get("properties", {})
    old_required, new_required = set(old.get("required", [])), set(new.get("required", []))
    for name in sorted(old_props.keys() | new_props.keys()):
        field = f"{path}.properties.{name}"
        if name not in old_props:
            classification = "breaking" if result or name in new_required else "additive"
            changes.append(Change(classification, field, "field added"))
            continue
        if name not in new_props:
            changes.append(Change("breaking", field, "field removed"))
            continue
        before, after = old_props[name], new_props[name]
        if before.get("type") != after.get("type"):
            changes.append(Change("breaking", field + ".type", "field type changed"))
        if "enum" in before or "enum" in after:
            previous, current = set(map(repr, before.get("enum", []))), set(map(repr, after.get("enum", [])))
            if previous != current:
                classification = "breaking" if not previous <= current else "ambiguous"
                changes.append(Change(classification, field + ".enum", "enum narrowed" if classification == "breaking" else "enum widened"))
        _compare_schema(before, after, field, result, changes)
        if name not in old_required and name in new_required:
            changes.append(Change("breaking", field, "optional field became required"))
        elif name in old_required and name not in new_required:
            changes.append(Change("ambiguous", field, "required field became optional"))


def compare(old: Contract, new: Contract) -> Analysis:
    changes: list[Change] = []
    previous = {tool["name"]: tool for tool in old.tools}
    current = {tool["name"]: tool for tool in new.tools}
    for name in sorted(previous.keys() | current.keys()):
        if name not in previous:
            changes.append(Change("additive", f"tools.{name}", "tool added"))
        elif name not in current:
            changes.append(Change("breaking", f"tools.{name}", "tool removed or renamed"))
        else:
            _compare_schema(previous[name]["parameters"], current[name]["parameters"],
                            f"tools.{name}.parameters", False, changes)
            _compare_schema(previous[name]["result"], current[name]["result"],
                            f"tools.{name}.result", True, changes)
    changes.sort(key=lambda change: (change.path, change.classification, change.explanation))
    return Analysis(tuple(changes))
