"""Versioned, bounded JSON plan schema and parser."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

MAX_BYTES = 1_048_576
MAX_TOOLS = 256
MAX_FIELDS = 128
MAX_NAME = 128
MAX_CAPABILITIES = 64
PRIMITIVES = frozenset(
    {"string", "integer", "number", "boolean", "object", "array", "null", "any"}
)
_TYPE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")


class PlanParseError(ValueError):
    """Invalid or out-of-bounds plan JSON."""


@dataclass(frozen=True)
class Input:
    name: str
    type: str
    source: str | None
    path: str


@dataclass(frozen=True)
class Tool:
    id: str
    dependencies: tuple[str, ...]
    inputs: tuple[Input, ...]
    outputs: tuple[tuple[str, str], ...]
    capabilities: tuple[str, ...]
    path: str


@dataclass(frozen=True)
class Plan:
    version: int
    tools: tuple[Tool, ...]


def _object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict) or any(not isinstance(k, str) for k in value):
        raise PlanParseError(f"{path}: expected an object")
    return value


def _name(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_NAME:
        raise PlanParseError(
            f"{path}: expected a non-empty string of at most {MAX_NAME} characters"
        )
    return value


def _type(value: Any, path: str) -> str:
    if not isinstance(value, str) or len(value) > MAX_NAME:
        raise PlanParseError(
            f"{path}: expected a type name of at most {MAX_NAME} characters"
        )
    if value.startswith("list[") and value.endswith("]"):
        inner = value[5:-1]
        if not inner or "[" in inner or "]" in inner:
            raise PlanParseError(f"{path}: malformed list type")
        _type(inner, path)
    elif (
        value not in PRIMITIVES
        and value not in {"text", "bool"}
        and not _TYPE_NAME.fullmatch(value)
    ):
        raise PlanParseError(f"{path}: malformed type name")
    return value


def parse_plan(data: str | bytes | dict[str, Any]) -> Plan:
    """Parse schema version 1. Raw JSON is capped before decoding."""
    if isinstance(data, bytes):
        if len(data) > MAX_BYTES:
            raise PlanParseError(f"input exceeds {MAX_BYTES} byte limit")
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PlanParseError("input is not valid UTF-8") from exc
    if isinstance(data, str):
        if len(data.encode("utf-8")) > MAX_BYTES:
            raise PlanParseError(f"input exceeds {MAX_BYTES} byte limit")
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise PlanParseError(
                f"JSON line {exc.lineno} column {exc.colno}: {exc.msg}"
            ) from exc
    root = _object(data, "$")
    if set(root) != {"version", "tools"}:
        raise PlanParseError("$: expected exactly 'version' and 'tools'")
    if root["version"] != 1 or isinstance(root["version"], bool):
        raise PlanParseError("$.version: unsupported schema version (expected 1)")
    raw_tools = root["tools"]
    if not isinstance(raw_tools, list) or len(raw_tools) > MAX_TOOLS:
        raise PlanParseError(f"$.tools: expected an array of at most {MAX_TOOLS} tools")
    tools: list[Tool] = []
    for i, raw in enumerate(raw_tools):
        p = f"$.tools[{i}]"
        obj = _object(raw, p)
        allowed = {"id", "depends_on", "inputs", "outputs", "requires"}
        if set(obj) - allowed or "id" not in obj:
            raise PlanParseError(
                f"{p}: expected id and optional depends_on, inputs, outputs, requires"
            )
        ident = _name(obj["id"], f"{p}.id")
        deps_raw = obj.get("depends_on", [])
        if not isinstance(deps_raw, list) or len(deps_raw) > MAX_TOOLS:
            raise PlanParseError(f"{p}.depends_on: expected an array")
        deps = tuple(_name(x, f"{p}.depends_on[{j}]") for j, x in enumerate(deps_raw))
        if len(set(deps)) != len(deps):
            raise PlanParseError(f"{p}.depends_on: duplicate dependency")
        inputs_raw = _object(obj.get("inputs", {}), f"{p}.inputs")
        outputs_raw = _object(obj.get("outputs", {}), f"{p}.outputs")
        if len(inputs_raw) > MAX_FIELDS or len(outputs_raw) > MAX_FIELDS:
            raise PlanParseError(f"{p}: input/output count exceeds {MAX_FIELDS}")
        inputs: list[Input] = []
        for name, spec in inputs_raw.items():
            n = _name(name, f"{p}.inputs key")
            ip = f"{p}.inputs.{n}"
            item = _object(spec, ip)
            if set(item) - {"type", "from"} or "type" not in item:
                raise PlanParseError(f"{ip}: expected type and optional from")
            source = item.get("from")
            if source is not None:
                source = _name(source, f"{ip}.from")
            inputs.append(Input(n, _type(item["type"], f"{ip}.type"), source, ip))
        outputs: list[tuple[str, str]] = []
        for name, typ in outputs_raw.items():
            n = _name(name, f"{p}.outputs key")
            outputs.append((n, _type(typ, f"{p}.outputs.{n}")))
        req_raw = obj.get("requires", [])
        if not isinstance(req_raw, list) or len(req_raw) > MAX_CAPABILITIES:
            raise PlanParseError(
                f"{p}.requires: expected an array of at most {MAX_CAPABILITIES} capabilities"
            )
        caps = tuple(_name(x, f"{p}.requires[{j}]") for j, x in enumerate(req_raw))
        if len(set(caps)) != len(caps):
            raise PlanParseError(f"{p}.requires: duplicate capability")
        tools.append(Tool(ident, deps, tuple(inputs), tuple(outputs), caps, p))
    return Plan(1, tuple(tools))
