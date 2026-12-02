"""Validated tool DAGs and deterministic discrete-event execution simulation."""

from __future__ import annotations

import heapq
import math
import random
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Tool:
    name: str
    distribution: Literal["constant", "uniform", "exponential"] = "constant"
    parameters: tuple[float, ...] = (1.0,)
    concurrency: int | None = None

    def __post_init__(self) -> None:
        if not self.name or (self.concurrency is not None and self.concurrency < 1):
            raise ValueError("tool names must be non-empty and concurrency limits positive")
        valid = {"constant": 1, "uniform": 2, "exponential": 1}
        if self.distribution not in valid or len(self.parameters) != valid[self.distribution]:
            raise ValueError("invalid service-time distribution parameters")
        if any(not math.isfinite(value) or value <= 0 for value in self.parameters):
            raise ValueError("service-time parameters must be positive")
        if self.distribution == "uniform" and self.parameters[0] > self.parameters[1]:
            raise ValueError("uniform lower bound must not exceed upper bound")

    def sample(self, rng: random.Random) -> float:
        if self.distribution == "constant":
            return self.parameters[0]
        if self.distribution == "uniform":
            return rng.uniform(*self.parameters)
        return rng.expovariate(1 / self.parameters[0])


@dataclass(frozen=True)
class Task:
    name: str
    tool: str
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class Graph:
    tools: tuple[Tool, ...]
    tasks: tuple[Task, ...]

    def __post_init__(self) -> None:
        tools = {tool.name: tool for tool in self.tools}
        tasks = {task.name: task for task in self.tasks}
        if len(tools) != len(self.tools) or len(tasks) != len(self.tasks):
            raise ValueError("tool and task names must be unique")
        if any(task.tool not in tools for task in self.tasks):
            raise ValueError("every task must reference a declared tool")
        if any(dep not in tasks for task in self.tasks for dep in task.dependencies):
            raise ValueError("every dependency must reference a declared task")
        if any(task.name in task.dependencies or len(set(task.dependencies)) != len(task.dependencies)
               for task in self.tasks):
            raise ValueError("self-dependencies and duplicate dependencies are invalid")
        remaining = {name: set(task.dependencies) for name, task in tasks.items()}
        children: dict[str, list[str]] = defaultdict(list)
        for task in self.tasks:
            for dependency in task.dependencies:
                children[dependency].append(task.name)
        ready = deque(name for name, deps in remaining.items() if not deps)
        visited = 0
        while ready:
            name = ready.popleft()
            visited += 1
            for child in children[name]:
                remaining[child].discard(name)
                if not remaining[child]:
                    ready.append(child)
        if visited != len(tasks):
            raise ValueError("task dependencies must form an acyclic graph")


def simulate(graph: Graph, workers: int, seed: int = 0, retries: int = 0,
             deadline: float | None = None, retry_probability: float = 0.0) -> dict[str, object]:
    """Simulate tasks using FIFO readiness, retries, bounded workers, and an optional deadline."""
    if workers < 1 or retries < 0 or not 0 <= retry_probability <= 1:
        raise ValueError("workers must be positive, retries non-negative, and probability in [0, 1]")
    if deadline is not None and (not math.isfinite(deadline) or deadline <= 0):
        raise ValueError("deadline must be positive")
    rng = random.Random(seed)
    task_by_name = {task.name: task for task in graph.tasks}
    tool_by_name = {tool.name: tool for tool in graph.tools}
    children: dict[str, list[str]] = defaultdict(list)
    remaining = {task.name: len(task.dependencies) for task in graph.tasks}
    for task in graph.tasks:
        for dep in task.dependencies:
            children[dep].append(task.name)
    ready = deque(task.name for task in graph.tasks if not task.dependencies)
    ready_since = {name: 0.0 for name in ready}
    # Event rows are (finish time, serial, task, sampled duration, queue start).
    events: list[tuple[float, int, str, float, float]] = []
    serial = 0
    running_by_tool: dict[str, int] = defaultdict(int)
    running = 0
    completed: set[str] = set()
    attempts: dict[str, int] = defaultdict(int)
    queues: dict[str, list[float]] = defaultdict(list)
    busy: dict[str, float] = defaultdict(float)
    finishes: dict[str, float] = {}
    first_starts: dict[str, float] = {}
    successful_durations: dict[str, float] = {}
    active_peak = 0
    now = 0.0
    while ready or events:
        launched = True
        while ready and running < workers and launched:
            launched = False
            for _ in range(len(ready)):
                name = ready.popleft()
                task = task_by_name[name]
                tool = tool_by_name[task.tool]
                if tool.concurrency is not None and running_by_tool[tool.name] >= tool.concurrency:
                    ready.append(name)
                    continue
                attempts[name] += 1
                duration = tool.sample(rng)
                queues[tool.name].append(now - ready_since[name])
                finish = now + duration
                heapq.heappush(events, (finish, serial, name, duration, now))
                first_starts.setdefault(name, now)
                serial += 1
                running += 1
                running_by_tool[tool.name] += 1
                active_peak = max(active_peak, running)
                launched = True
                break
        if not events:
            if ready:
                raise RuntimeError("scheduler cannot make progress under tool limits")
            break
        now = events[0][0]
        ending = []
        while events and events[0][0] <= now:
            ending.append(heapq.heappop(events))
        for finish, _, name, duration, start in ending:
            tool_name = task_by_name[name].tool
            running -= 1
            running_by_tool[tool_name] -= 1
            busy[tool_name] += duration
            if attempts[name] <= retries and rng.random() < retry_probability:
                ready.appendleft(name)
                ready_since[name] = finish
                continue
            completed.add(name)
            finishes[name] = finish
            successful_durations[name] = duration
            for child in children[name]:
                remaining[child] -= 1
                if remaining[child] == 0:
                    ready.append(child)
                    ready_since[child] = finish
    makespan = max(finishes.values(), default=0.0)
    # Realized critical path includes the final successful service time of each task.
    durations = successful_durations
    path_cost: dict[str, float] = {}
    parent: dict[str, str | None] = {}
    for task in _topological(graph):
        prior = max(task.dependencies, key=lambda dep: path_cost[dep], default=None)
        path_cost[task.name] = (path_cost[prior] if prior else 0.0) + durations[task.name]
        parent[task.name] = prior
    tail = max(path_cost, key=path_cost.get, default=None)
    critical_path = []
    while tail is not None:
        critical_path.append(tail)
        tail = parent[tail]
    critical_path.reverse()
    tools = {}
    for tool in graph.tools:
        demand = busy[tool.name]
        tools[tool.name] = {"queue_wait": sum(queues[tool.name]),
                            "mean_queue_wait": sum(queues[tool.name]) / len(queues[tool.name])
                            if queues[tool.name] else 0.0,
                            "utilization": min(1.0, demand / (makespan * min(workers, tool.concurrency or workers)))
                            if makespan else 0.0,
                            "service_time": demand,
                            "tasks": sum(task.tool == tool.name for task in graph.tasks)}
    return {"makespan": makespan, "deadline_missed": deadline is not None and makespan > deadline,
            "deadline": deadline, "completed_tasks": len(completed), "task_count": len(graph.tasks),
            "workers": workers, "peak_concurrency": active_peak, "retries": sum(attempts.values()) - len(completed),
            "critical_path": critical_path, "critical_path_duration": path_cost.get(critical_path[-1], 0.0)
            if critical_path else 0.0, "tools": tools,
            "task_times": {name: {"started_at": first_starts[name], "finished_at": finishes[name],
                                  "duration": successful_durations[name]}
                           for name in sorted(completed)}}


def _topological(graph: Graph) -> list[Task]:
    by_name = {task.name: task for task in graph.tasks}
    pending = {task.name: set(task.dependencies) for task in graph.tasks}
    ordered = []
    while pending:
        name = next(name for name, deps in pending.items() if not deps)
        ordered.append(by_name[name])
        del pending[name]
        for deps in pending.values():
            deps.discard(name)
    return ordered
