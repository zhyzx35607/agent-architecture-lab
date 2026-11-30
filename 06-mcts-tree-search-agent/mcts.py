"""Bounded UCB1 search with deterministic parallel rollouts and process pruning."""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from html import escape
import json
import math
from typing import Protocol


class Problem(Protocol):
    def actions(self, state: str) -> Mapping[str, str]: ...
    def verify(self, source: str, action: str, target: str) -> bool: ...
    def reward(self, state: str) -> float: ...


@dataclass
class Node:
    id: int
    state: str
    parent: Node | None = field(default=None, repr=False)
    action: str | None = None
    visits: int = 0
    reward_sum: float = 0.0
    virtual_visits: int = 0
    pending: bool = False
    children: list[Node] = field(default_factory=list, repr=False)
    untried: list[tuple[str, str]] | None = field(default=None, repr=False)
    exhausted: bool = False
    rejected_edges: int = 0
    direct_reward: float | None = None

    @property
    def mean(self) -> float:
        return self.reward_sum / self.visits if self.visits else 0.0

    def line(self) -> list[Node]:
        nodes = []
        current = self
        while current is not None:
            nodes.append(current)
            current = current.parent
        nodes.reverse()
        return nodes


def ucb1(node: Node, parent_visits: int, exploration: float, virtual_loss: float) -> float:
    effective_visits = node.visits + node.virtual_visits
    if not effective_visits:
        return math.inf
    adjusted_mean = (node.reward_sum - virtual_loss * node.virtual_visits) / effective_visits
    return adjusted_mean + exploration * math.sqrt(math.log(max(parent_visits, 1)) / effective_visits)


def _text(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValueError("State and action labels must contain 1–128 characters")
    if any(not character.isprintable() for character in value):
        raise ValueError("Control characters are forbidden in state and action labels")
    return value


class Search:
    def __init__(
        self,
        problem: Problem,
        start: str,
        *,
        depth: int = 8,
        batch_size: int = 4,
        exploration: float = math.sqrt(2),
        virtual_loss: float = 1.0,
    ):
        if type(depth) is not int or not 1 <= depth <= 64:
            raise ValueError("Depth must be an integer between 1 and 64")
        if type(batch_size) is not int or not 1 <= batch_size <= 32:
            raise ValueError("Batch size must be an integer between 1 and 32")
        for coefficient in (exploration, virtual_loss):
            if not math.isfinite(coefficient) or coefficient < 0:
                raise ValueError("Search coefficients must be finite and nonnegative")
        self.problem = problem
        self.depth = depth
        self.batch_size = batch_size
        self.exploration = exploration
        self.virtual_loss = virtual_loss
        self.root = Node(0, _text(start))
        self.nodes = [self.root]
        self.pruned: list[dict] = []
        self.completed_batches: list[int] = []

    def _actions(self, state: str) -> list[tuple[str, str]]:
        actions = self.problem.actions(state)
        if not isinstance(actions, Mapping) or len(actions) > 128:
            raise ValueError("Problem actions must map at most 128 labels to states")
        return sorted((_text(action), _text(target)) for action, target in actions.items())

    def _reserve(self, node: Node, ancestors: tuple[str, ...]) -> Node | None:
        if node.exhausted or node.pending:
            return None
        if node.untried is None:
            node.untried = self._actions(node.state) if len(ancestors) < self.depth else []
            if not node.untried:
                return node
        while node.untried:
            action, target = node.untried.pop(0)
            if target == node.state or target in ancestors:
                self._prune(node, action, target, "cycle")
                continue
            if not self.problem.verify(node.state, action, target):
                self._prune(node, action, target, "process rejected")
                continue
            child = self._child(node, action, target)
            child.pending = True
            return child

        selectable = [child for child in node.children if not child.exhausted and not child.pending]
        if not node.children:
            # A genuinely terminal node can be evaluated repeatedly. A node whose
            # candidates were all rejected is exhausted and cannot win the search.
            if node.rejected_edges:
                node.exhausted = True
                return None
            return node
        for child in sorted(
            selectable,
            key=lambda child: ucb1(child, node.visits + node.virtual_visits, self.exploration, self.virtual_loss),
            reverse=True,
        ):
            reserved = self._reserve(child, (*ancestors, node.state))
            if reserved is not None:
                return reserved
        node.exhausted = all(child.exhausted for child in node.children)
        return None

    def _child(self, node: Node, action: str, state: str) -> Node:
        child = Node(len(self.nodes), state, node, action)
        self.nodes.append(child)
        node.children.append(child)
        return child

    def _prune(self, node: Node, action: str, target: str, reason: str) -> None:
        node.rejected_edges += 1
        self.pruned.append({"parent": node.id, "action": action, "state": target, "reason": reason})

    def _rollout(self, selected: Node) -> tuple[float, bool] | None:
        line = selected.line()
        state = selected.state
        seen = {node.state for node in line}
        for _ in range(self.depth - len(line) + 1):
            actions = self._actions(state)
            if not actions:
                break
            for action, target in actions:
                if target not in seen and self.problem.verify(state, action, target):
                    state = target
                    seen.add(target)
                    break
            else:
                return None
        reward = self.problem.reward(state)
        if not math.isfinite(reward) or not 0 <= reward <= 1:
            raise ValueError("Reward must be finite and between 0 and 1")
        return reward, state == selected.state

    def _reserve_batch(self, size: int) -> list[Node]:
        batch = []
        try:
            for _ in range(size):
                node = self._reserve(self.root, ())
                if node is None:
                    break
                for ancestor in node.line():
                    ancestor.virtual_visits += 1
                batch.append(node)
        except BaseException:
            for node in batch:
                self._release(node)
            raise
        return batch

    def _release(self, node: Node) -> None:
        node.pending = False
        for ancestor in node.line():
            ancestor.virtual_visits -= 1

    def run(self, iterations: int) -> Search:
        if type(iterations) is not int or not 1 <= iterations <= 100_000:
            raise ValueError("Iteration budget must be an integer between 1 and 100000")
        with ThreadPoolExecutor(max_workers=self.batch_size) as workers:
            while iterations:
                batch = self._reserve_batch(min(self.batch_size, iterations))
                if not batch:
                    break
                try:
                    rewards = list(workers.map(self._rollout, batch))
                finally:
                    for node in batch:
                        self._release(node)
                for node, outcome in zip(batch, rewards):
                    if outcome is None:
                        # A single deterministic rollout can hit a dead end while
                        # another branch is valid. Only direct rejections prune nodes.
                        continue
                    reward, directly_evaluated = outcome
                    if directly_evaluated:
                        node.direct_reward = reward
                    for ancestor in node.line():
                        ancestor.visits += 1
                        ancestor.reward_sum += reward
                self.completed_batches.append(len(batch))
                iterations -= len(batch)
        return self

    def best_path(self) -> tuple[Node, ...]:
        complete = [node for node in self.nodes if node.direct_reward is not None]
        if complete:
            best = max(complete, key=lambda node: (node.direct_reward, node.visits, -node.id))
            return tuple(best.line())
        path = [self.root]
        while True:
            candidates = [child for child in path[-1].children if child.visits and not child.exhausted]
            if not candidates:
                return tuple(path)
            path.append(max(candidates, key=lambda child: (child.mean, child.visits, -child.id)))

    def tree_rows(self) -> list[dict]:
        return [
            {
                "id": str(node.id),
                "parent": str(node.parent.id) if node.parent else None,
                "state": node.state,
                "action": node.action,
                "visits": node.visits,
                "mean": node.mean,
                "direct_reward": node.direct_reward,
                "exhausted": node.exhausted,
            }
            for node in self.nodes
        ]

    def to_json(self) -> str:
        return json.dumps(
            {"nodes": self.tree_rows(), "pruned": self.pruned, "best_path": [str(node.id) for node in self.best_path()]},
            ensure_ascii=False,
        )

    def to_ascii(self) -> str:
        lines = []

        def visit(node: Node, prefix: str, connector: str) -> None:
            lines.append(f"{prefix}{connector}{node.state} [{node.visits} @ {node.mean:.3f}]")
            padding = prefix + ("    " if connector == "`-- " else "|   " if connector else "")
            for index, child in enumerate(node.children):
                visit(child, padding, "`-- " if index == len(node.children) - 1 else "|-- ")

        visit(self.root, "", "")
        return "\n".join(lines)

    def to_svg(self) -> str:
        positions = {node.id: (24 + 180 * (len(node.line()) - 1), 28 + 28 * i) for i, node in enumerate(self.nodes)}
        width = 180 * max(len(node.line()) for node in self.nodes) + 900
        height = 28 * (len(self.nodes) + 1)
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img">',
            "<title>MCTS search tree</title>",
        ]
        for node in self.nodes:
            if node.parent is not None:
                x, y = positions[node.id]
                parent_x, parent_y = positions[node.parent.id]
                parts.append(
                    f'<path d="M {parent_x} {parent_y} H {x - 10} V {y} H {x}" fill="none" stroke="#64748b"/>'
                )
        for node in self.nodes:
            x, y = positions[node.id]
            parts.append(f'<circle cx="{x}" cy="{y}" r="4" fill="#2563eb"/>')
            parts.append(
                f'<text x="{x + 10}" y="{y - 3}" font-family="monospace" font-size="12">'
                f"{escape(node.state)} ({node.visits}, {node.mean:.3f})</text>"
            )
        parts.append("</svg>")
        return "\n".join(parts)
