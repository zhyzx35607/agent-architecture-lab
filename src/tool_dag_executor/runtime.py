"""Typed DAG validation and bounded asynchronous tool execution."""

from __future__ import annotations

import asyncio
import inspect
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum


@dataclass(frozen=True)
class TypeContract:
    """A runtime-checkable Python type contract."""

    python_type: type | tuple[type, ...]

    def accepts(self, value: object) -> bool:
        return isinstance(value, self.python_type)

    def accepts_contract(self, source: TypeContract) -> bool:
        targets = (
            self.python_type
            if isinstance(self.python_type, tuple)
            else (self.python_type,)
        )
        sources = (
            source.python_type
            if isinstance(source.python_type, tuple)
            else (source.python_type,)
        )
        return all(
            any(issubclass(candidate, target) for target in targets)
            for candidate in sources
        )


@dataclass(frozen=True)
class InputPort:
    name: str
    contract: TypeContract
    required: bool = True


@dataclass(frozen=True)
class OutputPort:
    name: str
    contract: TypeContract


@dataclass(frozen=True)
class Binding:
    """Binds an input to a constant or another node's named output."""

    input_name: str
    source_node: str | None = None
    source_output: str | None = None
    value: object = None

    @classmethod
    def constant(cls, input_name: str, value: object) -> Binding:
        return cls(input_name=input_name, value=value)

    @classmethod
    def output(cls, input_name: str, source_node: str, source_output: str) -> Binding:
        return cls(
            input_name=input_name, source_node=source_node, source_output=source_output
        )


ToolCallable = Callable[
    [Mapping[str, object]], Mapping[str, object] | Awaitable[Mapping[str, object]]
]


@dataclass(frozen=True)
class ToolNode:
    node_id: str
    tool: ToolCallable
    inputs: tuple[InputPort, ...] = ()
    outputs: tuple[OutputPort, ...] = ()
    bindings: tuple[Binding, ...] = ()


@dataclass(frozen=True)
class ExecutionPolicy:
    max_concurrency: int = 4
    fail_fast: bool = False

    def __post_init__(self) -> None:
        if self.max_concurrency < 1:
            raise ValueError("max_concurrency must be positive")


@dataclass(frozen=True)
class ToolDAG:
    nodes: tuple[ToolNode, ...]
    policy: ExecutionPolicy = field(default_factory=ExecutionPolicy)
    entry_nodes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
    node_id: str | None = None


class ExecutionError(ValueError):
    """Preflight errors with machine-readable diagnostics."""

    def __init__(self, issues: Sequence[ValidationIssue]):
        self.issues = tuple(issues)
        super().__init__("; ".join(issue.message for issue in issues))


class NodeState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DEPENDENCY_FAILED = "dependency_failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class ToolContext:
    node_id: str


@dataclass(frozen=True)
class NodeResult:
    state: NodeState
    outputs: Mapping[str, object] = field(default_factory=dict)
    error: Mapping[str, str] | None = None
    failed_dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExecutionLedger:
    nodes: Mapping[str, NodeResult]
    max_running: int


def _index(
    dag: ToolDAG,
) -> tuple[dict[str, ToolNode], dict[str, set[str]], dict[str, set[str]]]:
    nodes = {node.node_id: node for node in dag.nodes}
    dependencies: dict[str, set[str]] = {node_id: set() for node_id in nodes}
    dependents: dict[str, set[str]] = defaultdict(set)
    for node in dag.nodes:
        for binding in node.bindings:
            if binding.source_node is not None:
                dependencies[node.node_id].add(binding.source_node)
                dependents[binding.source_node].add(node.node_id)
    return nodes, dependencies, dependents


def validate(dag: ToolDAG) -> None:
    """Validate node structure, bindings, types, cycles, and graph reachability."""
    issues: list[ValidationIssue] = []
    ids = [node.node_id for node in dag.nodes]
    if any(not node_id for node_id in ids):
        issues.append(ValidationIssue("invalid_node_id", "node ids must be non-empty"))
    if len(set(ids)) != len(ids):
        issues.append(ValidationIssue("duplicate_node", "node ids must be unique"))
    nodes, dependencies, dependents = _index(dag)
    for node in dag.nodes:
        inputs = {port.name: port for port in node.inputs}
        outputs = {port.name: port for port in node.outputs}
        if len(inputs) != len(node.inputs) or len(outputs) != len(node.outputs):
            issues.append(
                ValidationIssue(
                    "duplicate_port", "port names must be unique", node.node_id
                )
            )
        bound: set[str] = set()
        for binding in node.bindings:
            if binding.input_name in bound:
                issues.append(
                    ValidationIssue(
                        "duplicate_binding",
                        f"input {binding.input_name!r} is bound more than once",
                        node.node_id,
                    )
                )
            bound.add(binding.input_name)
            target = inputs.get(binding.input_name)
            if target is None:
                issues.append(
                    ValidationIssue(
                        "unknown_input",
                        f"unknown input {binding.input_name!r}",
                        node.node_id,
                    )
                )
                continue
            if binding.source_node is None:
                if binding.source_output is not None:
                    issues.append(
                        ValidationIssue(
                            "invalid_binding",
                            "constant binding cannot name an output",
                            node.node_id,
                        )
                    )
                elif not target.contract.accepts(binding.value):
                    issues.append(
                        ValidationIssue(
                            "incompatible_constant",
                            f"constant for {binding.input_name!r} violates its type contract",
                            node.node_id,
                        )
                    )
            elif binding.source_output is None:
                issues.append(
                    ValidationIssue(
                        "invalid_binding",
                        "output binding requires a source output",
                        node.node_id,
                    )
                )
            elif binding.source_node not in nodes:
                issues.append(
                    ValidationIssue(
                        "missing_dependency",
                        f"source node {binding.source_node!r} does not exist",
                        node.node_id,
                    )
                )
            else:
                source = {
                    port.name: port for port in nodes[binding.source_node].outputs
                }.get(binding.source_output)
                if source is None:
                    issues.append(
                        ValidationIssue(
                            "missing_output",
                            f"source output {binding.source_output!r} does not exist",
                            node.node_id,
                        )
                    )
                elif not target.contract.accepts_contract(source.contract):
                    issues.append(
                        ValidationIssue(
                            "incompatible_types",
                            f"output {binding.source_node}.{binding.source_output} cannot bind to {binding.input_name!r}",
                            node.node_id,
                        )
                    )
        for port in node.inputs:
            if port.required and port.name not in bound:
                issues.append(
                    ValidationIssue(
                        "missing_binding",
                        f"required input {port.name!r} has no binding",
                        node.node_id,
                    )
                )
    indegree = {
        node_id: len(deps & nodes.keys()) for node_id, deps in dependencies.items()
    }
    ready = deque(
        sorted(node_id for node_id, degree in indegree.items() if degree == 0)
    )
    visited: set[str] = set()
    while ready:
        node_id = ready.popleft()
        visited.add(node_id)
        for child in sorted(dependents[node_id]):
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
    if len(visited) != len(nodes):
        issues.append(ValidationIssue("cycle", "workflow contains a dependency cycle"))
    roots = (
        set(dag.entry_nodes)
        if dag.entry_nodes
        else {node_id for node_id in nodes if not dependencies[node_id]}
    )
    missing_roots = roots - nodes.keys()
    if missing_roots:
        issues.append(
            ValidationIssue(
                "missing_entry", f"entry nodes do not exist: {sorted(missing_roots)}"
            )
        )
    reachable = set(roots & nodes.keys())
    queue = deque(sorted(reachable))
    while queue:
        for child in sorted(dependents[queue.popleft()]):
            if child not in reachable:
                reachable.add(child)
                queue.append(child)
    if nodes and reachable != nodes.keys():
        issues.append(
            ValidationIssue(
                "unreachable",
                f"nodes are unreachable from workflow entries: {sorted(nodes.keys() - reachable)}",
            )
        )
    if issues:
        raise ExecutionError(issues)


async def execute(dag: ToolDAG) -> ExecutionLedger:
    """Execute a validated DAG with bounded parallelism and stable ready ordering."""
    validate(dag)
    nodes, dependencies, dependents = _index(dag)
    remaining = {node_id: set(deps) for node_id, deps in dependencies.items()}
    results = {node_id: NodeResult(NodeState.PENDING) for node_id in nodes}
    ready = sorted(node_id for node_id, deps in remaining.items() if not deps)
    running: dict[
        asyncio.Task[tuple[str, Mapping[str, object] | None, BaseException | None]], str
    ] = {}
    active = 0
    max_running = 0

    async def invoke(
        node: ToolNode, inputs: Mapping[str, object]
    ) -> Mapping[str, object]:
        result = node.tool(inputs)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, Mapping):
            raise TypeError("tool must return a mapping of named outputs")
        declared = {port.name: port for port in node.outputs}
        if set(result) != set(declared):
            raise ValueError("tool outputs do not match declared output ports")
        for name, value in result.items():
            if not declared[name].contract.accepts(value):
                raise TypeError(f"output {name!r} violates its type contract")
        return dict(result)

    while ready or running:
        while ready and len(running) < dag.policy.max_concurrency:
            node_id = ready.pop(0)
            node = nodes[node_id]
            failed = tuple(
                sorted(
                    dep
                    for dep in dependencies[node_id]
                    if results[dep].state != NodeState.SUCCEEDED
                )
            )
            if failed:
                results[node_id] = NodeResult(
                    NodeState.DEPENDENCY_FAILED,
                    error={
                        "code": "dependency_failed",
                        "message": "one or more dependencies failed",
                    },
                    failed_dependencies=failed,
                )
                for child in sorted(dependents[node_id]):
                    remaining[child].discard(node_id)
                    if (
                        not remaining[child]
                        and child not in ready
                        and child not in running.values()
                    ):
                        ready.append(child)
                ready.sort()
                continue
            inputs: dict[str, object] = {}
            for binding in node.bindings:
                inputs[binding.input_name] = (
                    binding.value
                    if binding.source_node is None
                    else results[binding.source_node].outputs[binding.source_output]
                )
            results[node_id] = NodeResult(NodeState.RUNNING)
            task = asyncio.create_task(invoke(node, inputs))
            running[task] = node_id
            active += 1
            max_running = max(max_running, active)
        if not running:
            continue
        completed, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
        # Process simultaneous completions by node id, independent of task-set iteration order.
        for task in sorted(completed, key=lambda item: running[item]):
            node_id = running.pop(task)
            active -= 1
            try:
                outputs = task.result()
            except asyncio.CancelledError:
                results[node_id] = NodeResult(NodeState.CANCELLED)
            except Exception as exc:  # noqa: BLE001 - tool exceptions become ledger failures
                results[node_id] = NodeResult(
                    NodeState.FAILED,
                    error={
                        "code": "tool_error",
                        "type": type(exc).__name__,
                        "message": str(exc),
                    },
                )
            else:
                results[node_id] = NodeResult(NodeState.SUCCEEDED, outputs=outputs)
            if dag.policy.fail_fast and results[node_id].state == NodeState.FAILED:
                for pending in running:
                    pending.cancel()
                await asyncio.gather(*running, return_exceptions=True)
                for pending, pending_id in tuple(running.items()):
                    results[pending_id] = NodeResult(NodeState.CANCELLED)
                running.clear()
                for pending_id, result in tuple(results.items()):
                    if result.state == NodeState.PENDING:
                        results[pending_id] = NodeResult(NodeState.CANCELLED)
                ready.clear()
                break
            for child in sorted(dependents[node_id]):
                remaining[child].discard(node_id)
                if (
                    not remaining[child]
                    and child not in ready
                    and child not in running.values()
                ):
                    ready.append(child)
        ready.sort()
    return ExecutionLedger(nodes=results, max_running=max_running)
