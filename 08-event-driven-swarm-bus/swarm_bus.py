"""An in-process asyncio bus with bounded queues and fenced task leases."""
import asyncio
from collections import deque
from dataclasses import dataclass
import json
import math
import re
import time


class Backpressure(RuntimeError):
    pass


class CircuitOpen(RuntimeError):
    pass


class LeaseLost(RuntimeError):
    pass


def _label(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w.-]{1,80}", value):
        raise ValueError("invalid bus label")
    return value


def _duration(value):
    if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError("duration must be finite and positive")
    return value


def _payload(value):
    encoded = json.dumps(value, allow_nan=False, ensure_ascii=True)
    if len(encoded) > 16384:
        raise ValueError("payload exceeds bus limit")
    return encoded


@dataclass(frozen=True)
class Event:
    identifier: int
    actor: str
    kind: str
    topic: str
    parents: tuple[int, ...]
    vector: tuple[tuple[str, int], ...]
    depth: int
    encoded: str

    @property
    def payload(self):
        return json.loads(self.encoded)

    def trace(self):
        return {
            "kind": self.kind,
            "label": f"{self.kind} {self.topic}",
            "data": {
                "actor": self.actor, "topic": self.topic, "id": self.identifier,
                "parents": list(self.parents), "vector": dict(self.vector),
                "payload": self.payload,
            },
        }


@dataclass(frozen=True)
class Lease:
    task: int
    worker: str
    fence: int
    expires: float
    source: Event

    @property
    def payload(self):
        return self.source.payload


class SwarmBus:
    def __init__(self, *, task_capacity=32, max_attempts=3, max_depth=12,
                 topic_repetitions=2, clock=time.monotonic):
        bounds = (task_capacity, max_attempts, max_depth, topic_repetitions)
        if any(type(value) is not int or value < 1 for value in bounds):
            raise ValueError("bus bounds must be positive integers")
        self._task_capacity = task_capacity
        self._max_attempts = max_attempts
        self._max_depth = max_depth
        self._topic_repetitions = topic_repetitions
        self._clock = clock
        self._condition = asyncio.Condition()
        self._events = {}
        self._vectors = {}
        self._subscribers = {}
        self._pending = deque()
        self._active = {}
        self._attempts = {}
        self._last = {}

    def trace(self):
        return [event.trace() for event in self._events.values()]

    def _append(self, actor, kind, topic, encoded, parents=()):
        parents = tuple(dict.fromkeys(parents))
        vector = self._vectors.get(actor, {}).copy()
        depth = 0
        for parent in parents:
            previous = self._events[parent]
            depth = max(depth, previous.depth + 1)
            for member, count in previous.vector:
                vector[member] = max(vector.get(member, 0), count)
        vector[actor] = vector.get(actor, 0) + 1
        self._vectors[actor] = vector
        identifier = len(self._events) + 1
        event = Event(identifier, actor, kind, topic, parents, tuple(sorted(vector.items())),
                      depth, encoded)
        self._events[identifier] = event
        return event

    async def subscribe(self, subscriber, topic, *, capacity=8):
        key = (_label(subscriber), _label(topic))
        if type(capacity) is not int or capacity < 1:
            raise ValueError("subscription capacity must be positive")
        async with self._condition:
            if key in self._subscribers:
                raise ValueError("subscription already exists")
            self._subscribers[key] = deque(maxlen=capacity)

    async def unsubscribe(self, subscriber, topic):
        async with self._condition:
            self._subscribers.pop((subscriber, topic), None)
            self._condition.notify_all()

    async def receive(self, subscriber, topic, *, timeout=1):
        key = (_label(subscriber), _label(topic))
        async with asyncio.timeout(_duration(timeout)):
            async with self._condition:
                await self._condition.wait_for(
                    lambda: key not in self._subscribers or bool(self._subscribers[key])
                )
                if key not in self._subscribers:
                    raise KeyError("unknown subscription")
                event = self._subscribers[key].popleft()
                self._condition.notify_all()
                return event

    def _check_lineage(self, topic, parents):
        if any(type(parent) is not int or parent not in self._events for parent in parents):
            raise ValueError("unknown causal parent")
        # Traverse the ancestor DAG once. A repeated topic across sibling branches
        # does not count as a loop unless it repeats down an individual path.
        repetitions = {}
        for identifier in self._ancestors(parents):
            event = self._events[identifier]
            if event.depth >= self._max_depth - 1:
                raise CircuitOpen("causal depth limit")
            repetitions[identifier] = (
                max((repetitions[parent] for parent in event.parents), default=0)
                + (event.kind in {"publish", "enqueue"} and event.topic == topic)
            )
        if any(repetitions[parent] >= self._topic_repetitions for parent in parents):
            raise CircuitOpen("repeated topic in causal lineage")

    def _ancestors(self, parents):
        pending = list(parents)
        seen = set()
        while pending:
            identifier = pending.pop()
            if identifier not in seen:
                seen.add(identifier)
                pending.extend(self._events[identifier].parents)
        # IDs are assigned in causal order.
        return sorted(seen)

    async def publish(self, actor, topic, payload, *, parents=(), timeout=None):
        _label(actor)
        _label(topic)
        parents = tuple(parents)
        encoded = _payload(payload)
        async with asyncio.timeout(None if timeout is None else _duration(timeout)):
            async with self._condition:
                try:
                    self._check_lineage(topic, parents)
                except CircuitOpen:
                    self._append(actor, "circuit-open", topic, "null", parents)
                    raise

                def destinations():
                    return [queue for (_, subscribed), queue in self._subscribers.items()
                            if subscribed == topic]

                def available():
                    return all(len(queue) < queue.maxlen for queue in destinations())

                if timeout is None and not available():
                    raise Backpressure("subscriber queue is full")
                await self._condition.wait_for(available)
                event = self._append(actor, "publish", topic, encoded, parents)
                for queue in destinations():
                    queue.append(event)
                self._condition.notify_all()
                return event

    async def enqueue(self, actor, topic, payload, *, parents=()):
        _label(actor)
        _label(topic)
        encoded = _payload(payload)
        parents = tuple(parents)
        async with self._condition:
            self._reap()
            if len(self._attempts) >= self._task_capacity:
                raise Backpressure("task queue is full")
            try:
                self._check_lineage(topic, parents)
            except CircuitOpen:
                self._append(actor, "circuit-open", topic, "null", parents)
                raise
            task = self._append(actor, "enqueue", topic, encoded, parents)
            self._attempts[task.identifier] = 0
            self._last[task.identifier] = task.identifier
            self._pending.append(task.identifier)
            self._condition.notify_all()
            return task.identifier

    def _reap(self):
        now = self._clock()
        expired = []
        for task, lease in tuple(self._active.items()):
            if lease.expires > now:
                continue
            del self._active[task]
            retry = self._attempts[task] < self._max_attempts
            event = self._append("scheduler", "requeue" if retry else "dead-letter",
                                 lease.source.topic, "null", (self._last[task],))
            if retry:
                self._last[task] = event.identifier
                self._pending.append(task)
            else:
                del self._attempts[task]
                del self._last[task]
            expired.append(task)
        if expired:
            self._condition.notify_all()
        return tuple(expired)

    async def reap(self):
        async with self._condition:
            return self._reap()

    async def claim(self, worker, *, duration=5, timeout=None):
        _label(worker)
        _duration(duration)
        expires_at = None if timeout is None else asyncio.get_running_loop().time() + _duration(timeout)
        async with self._condition:
            while True:
                self._reap()
                if self._pending:
                    task = self._pending.popleft()
                    source = self._events[task]
                    self._attempts[task] += 1
                    event = self._append(worker, "claim", source.topic, "null", (self._last[task],))
                    lease = Lease(task, worker, event.identifier, self._clock() + duration, source)
                    self._active[task] = lease
                    self._last[task] = event.identifier
                    return lease

                if expires_at is None and not self._active:
                    return None
                if expires_at is not None and asyncio.get_running_loop().time() >= expires_at:
                    raise TimeoutError

                wait_for_lease = min(
                    (lease.expires for lease in self._active.values()), default=None
                )
                try:
                    if wait_for_lease is None:
                        if expires_at is None:
                            await self._condition.wait()
                        else:
                            remaining = expires_at - asyncio.get_running_loop().time()
                            async with asyncio.timeout(remaining):
                                await self._condition.wait()
                    else:
                        lease_delay = max(0, wait_for_lease - self._clock())
                        if expires_at is not None:
                            timeout_delay = expires_at - asyncio.get_running_loop().time()
                            if timeout_delay <= lease_delay:
                                async with asyncio.timeout(timeout_delay):
                                    await self._condition.wait()
                            else:
                                async with asyncio.timeout(lease_delay):
                                    await self._condition.wait()
                        else:
                            async with asyncio.timeout(lease_delay):
                                await self._condition.wait()
                except TimeoutError:
                    if expires_at is not None and asyncio.get_running_loop().time() >= expires_at:
                        raise
                    continue

    def _check_lease(self, lease):
        self._reap()
        if self._active.get(lease.task) is not lease:
            raise LeaseLost("lease is expired, superseded, or unrecognized")

    async def renew(self, lease, *, duration=5):
        _duration(duration)
        async with self._condition:
            self._check_lease(lease)
            event = self._append(lease.worker, "renew", lease.source.topic,
                                 "null", (self._last[lease.task],))
            renewed = Lease(lease.task, lease.worker, lease.fence,
                            max(lease.expires, self._clock() + duration), lease.source)
            self._last[lease.task] = event.identifier
            self._active[lease.task] = renewed
            self._condition.notify_all()
            return renewed

    async def complete(self, lease, result):
        encoded = _payload(result)
        async with self._condition:
            self._check_lease(lease)
            event = self._append(lease.worker, "complete", lease.source.topic,
                                 encoded, (self._last[lease.task],))
            del self._active[lease.task]
            del self._attempts[lease.task]
            del self._last[lease.task]
            self._condition.notify_all()
            return event
