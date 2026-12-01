"""Dependency, type, and capability validation for tool plans."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .schema import Plan, Tool, parse_plan


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    path: str
    related: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "path": self.path,
        }
        if self.related:
            result["related"] = list(self.related)
        return result


class CompileError(ValueError):
    def __init__(self, diagnostics: Iterable[Diagnostic]):
        self.items = tuple(diagnostics)
        self.diagnostics = [item.to_dict() for item in self.items]
        super().__init__("; ".join(item.message for item in self.items))


@dataclass(frozen=True)
class CompiledPlan:
    version: int
    tools: tuple[dict[str, Any], ...]
    waves: tuple[tuple[str, ...], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "tools": [dict(tool) for tool in self.tools],
            "waves": [list(wave) for wave in self.waves],
        }


def _compatible(expected: str, actual: str) -> bool:
    aliases = {"text": "string", "bool": "boolean"}
    expected = aliases.get(expected, expected)
    actual = aliases.get(actual, actual)
    if expected == "any" or actual == "any" or expected == actual:
        return True
    if expected == "number" and actual == "integer":
        return True
    if expected.startswith("list[") and actual.startswith("list["):
        return _compatible(expected[5:-1], actual[5:-1])
    return False


def compile_plan(
    data: Plan | str | bytes | dict[str, Any], capabilities: Iterable[str] = ()
) -> CompiledPlan:
    """Validate plan and return canonical plan plus deterministic parallel waves.

    Capabilities are the capabilities available to the executor. No executor or
    external tool is invoked by this function.
    """
    plan = data if isinstance(data, Plan) else parse_plan(data)
    diagnostics: list[Diagnostic] = []
    by_id: dict[str, Tool] = {}
    for tool in plan.tools:
        if tool.id in by_id:
            diagnostics.append(
                Diagnostic(
                    "duplicate_tool",
                    f"tool id {tool.id!r} is declared more than once",
                    f"{tool.path}.id",
                    (by_id[tool.id].path + ".id",),
                )
            )
        else:
            by_id[tool.id] = tool

    outputs: dict[str, list[tuple[Tool, str, str]]] = {}
    for tool in plan.tools:
        for name, typ in tool.outputs:
            outputs.setdefault(name, []).append(
                (tool, typ, f"{tool.path}.outputs.{name}")
            )

    available = set(capabilities)
    edges: dict[str, set[str]] = {ident: set() for ident in by_id}
    for tool in by_id.values():
        for dep in tool.dependencies:
            if dep not in by_id:
                diagnostics.append(
                    Diagnostic(
                        "missing_dependency",
                        f"dependency {dep!r} does not name a declared tool",
                        f"{tool.path}.depends_on",
                        (),
                    )
                )
            else:
                edges[tool.id].add(dep)
        for capability in tool.capabilities:
            if capability not in available:
                diagnostics.append(
                    Diagnostic(
                        "missing_capability",
                        f"tool {tool.id!r} requires unavailable capability {capability!r}",
                        f"{tool.path}.requires",
                        (),
                    )
                )
        for inp in tool.inputs:
            if inp.source is None:
                continue
            if "." in inp.source:
                producer, output_name = inp.source.rsplit(".", 1)
                producer_tool = by_id.get(producer)
                if producer_tool is None:
                    diagnostics.append(
                        Diagnostic(
                            "missing_dependency",
                            f"input source tool {producer!r} is not declared",
                            inp.path + ".from",
                        )
                    )
                    continue
                match = next(
                    (
                        (typ, f"{producer_tool.path}.outputs.{name}")
                        for name, typ in producer_tool.outputs
                        if name == output_name
                    ),
                    None,
                )
                if match is None:
                    diagnostics.append(
                        Diagnostic(
                            "missing_output",
                            f"tool {producer!r} does not declare output {output_name!r}",
                            inp.path + ".from",
                            (producer_tool.path + ".outputs",),
                        )
                    )
                    continue
                actual, producer_path = match
                edges[tool.id].add(producer)
            else:
                candidates = outputs.get(inp.source, [])
                if not candidates:
                    diagnostics.append(
                        Diagnostic(
                            "missing_output",
                            f"no tool declares output {inp.source!r}",
                            inp.path + ".from",
                        )
                    )
                    continue
                if len(candidates) > 1:
                    diagnostics.append(
                        Diagnostic(
                            "ambiguous_producer",
                            f"output {inp.source!r} has multiple producers",
                            inp.path + ".from",
                            tuple(item[2] for item in candidates),
                        )
                    )
                    continue
                producer_tool, actual, producer_path = candidates[0]
                edges[tool.id].add(producer_tool.id)
            if not _compatible(inp.type, actual):
                diagnostics.append(
                    Diagnostic(
                        "type_mismatch",
                        f"input {inp.name!r} expects {inp.type}, but {inp.source!r} produces {actual}",
                        inp.path + ".type",
                        (producer_path,),
                    )
                )
    if diagnostics:
        raise CompileError(diagnostics)

    # Kahn's algorithm, collecting all currently-ready nodes into each wave.
    remaining = {name: set(deps) for name, deps in edges.items()}
    waves: list[tuple[str, ...]] = []
    scheduled: set[str] = set()
    while remaining:
        ready = tuple(sorted(name for name, deps in remaining.items() if not deps))
        if not ready:
            cycle_nodes = tuple(sorted(remaining))
            cycle_paths = tuple(by_id[name].path for name in cycle_nodes)
            raise CompileError(
                [
                    Diagnostic(
                        "dependency_cycle",
                        "dependency graph contains a cycle among: "
                        + ", ".join(cycle_nodes),
                        cycle_paths[0],
                        cycle_paths[1:],
                    )
                ]
            )
        waves.append(ready)
        scheduled.update(ready)
        for name in ready:
            del remaining[name]
        for deps in remaining.values():
            deps.difference_update(ready)

    canonical_tools: list[dict[str, Any]] = []
    for tool in sorted(by_id.values(), key=lambda item: item.id):
        canonical_tools.append(
            {
                "id": tool.id,
                "depends_on": sorted(edges[tool.id]),
                "inputs": {
                    inp.name: {
                        "type": inp.type,
                        **(
                            {"from": _canonical_source(inp.source, outputs, by_id)}
                            if inp.source
                            else {}
                        ),
                    }
                    for inp in sorted(tool.inputs, key=lambda item: item.name)
                },
                "outputs": dict(sorted(tool.outputs)),
                "requires": sorted(tool.capabilities),
            }
        )
    return CompiledPlan(plan.version, tuple(canonical_tools), tuple(waves))


def _canonical_source(
    source: str | None,
    outputs: dict[str, list[tuple[Tool, str, str]]],
    by_id: dict[str, Tool],
) -> str:
    assert source is not None
    if "." in source:
        return source
    # It is unambiguous here because ambiguous sources already failed validation.
    return f"{outputs[source][0][0].id}.{source}"
