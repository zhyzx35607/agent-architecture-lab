import asyncio
import unittest

from swarm_bus import Backpressure, CircuitOpen, LeaseLost, SwarmBus


class SwarmTests(unittest.IsolatedAsyncioTestCase):
    async def test_publish_reaches_subscriber(self):
        bus = SwarmBus()
        await bus.subscribe("worker", "updates")
        event = await bus.publish("producer", "updates", {"n": 2})
        received = await bus.receive("worker", "updates")
        self.assertEqual(event.identifier, received.identifier)
        self.assertEqual({"n": 2}, received.payload)

    async def test_subscribers_receive_same_event(self):
        bus = SwarmBus()
        await bus.subscribe("one", "topic")
        await bus.subscribe("two", "topic")
        event = await bus.publish("writer", "topic", {})
        self.assertEqual(event, await bus.receive("one", "topic"))
        self.assertEqual(event, await bus.receive("two", "topic"))

    async def test_duplicate_subscription_rejected(self):
        bus = SwarmBus()
        await bus.subscribe("worker", "topic")
        with self.assertRaises(ValueError):
            await bus.subscribe("worker", "topic")

    async def test_unknown_subscriber_wait_fails(self):
        bus = SwarmBus()
        with self.assertRaises(KeyError):
            await bus.receive("nobody", "topic", timeout=0.01)

    async def test_receive_timeout(self):
        bus = SwarmBus()
        await bus.subscribe("worker", "topic")
        with self.assertRaises(TimeoutError):
            await bus.receive("worker", "topic", timeout=0.01)

    async def test_full_queue_immediate_backpressure(self):
        bus = SwarmBus()
        await bus.subscribe("worker", "topic", capacity=1)
        await bus.publish("writer", "topic", {"n": 1})
        with self.assertRaises(Backpressure):
            await bus.publish("writer", "topic", {"n": 2})

    async def test_receive_releases_backpressure(self):
        bus = SwarmBus()
        await bus.subscribe("worker", "topic", capacity=1)
        await bus.publish("writer", "topic", {"n": 1})
        await bus.receive("worker", "topic")
        event = await bus.publish("writer", "topic", {"n": 2})
        self.assertEqual({"n": 2}, event.payload)

    async def test_publish_parent_must_exist(self):
        bus = SwarmBus()
        with self.assertRaises(ValueError):
            await bus.publish("writer", "topic", {}, parents=(999,))

    async def test_publish_records_causal_vector(self):
        bus = SwarmBus()
        first = await bus.publish("one", "a", {})
        second = await bus.publish("two", "b", {}, parents=(first.identifier,))
        self.assertEqual({"one": 1, "two": 1}, dict(second.vector))

    async def test_trace_schema(self):
        bus = SwarmBus()
        await bus.publish("worker", "topic", {"ok": True})
        self.assertEqual({"kind", "label", "data"}, set(bus.trace()[0]))

    async def test_trace_records_actor_lane(self):
        bus = SwarmBus()
        event = await bus.publish("worker", "topic", {})
        self.assertEqual("worker", event.trace()["data"]["actor"])

    async def test_payload_is_defensively_decoded(self):
        bus = SwarmBus()
        event = await bus.publish("writer", "topic", {"a": [1]})
        result = event.payload
        result["a"].append(2)
        self.assertEqual({"a": [1]}, event.payload)

    async def test_nan_payload_rejected(self):
        bus = SwarmBus()
        with self.assertRaises(ValueError):
            await bus.publish("writer", "topic", {"value": float("nan")})

    async def test_oversized_payload_rejected(self):
        bus = SwarmBus()
        with self.assertRaises(ValueError):
            await bus.publish("writer", "topic", "x" * 20000)

    async def test_unsubscribe_discards_subscription(self):
        bus = SwarmBus()
        await bus.subscribe("worker", "topic")
        await bus.unsubscribe("worker", "topic")
        with self.assertRaises(KeyError):
            await bus.receive("worker", "topic", timeout=0.01)

    async def test_enqueue_claim_complete(self):
        bus = SwarmBus()
        task = await bus.enqueue("planner", "lookup", {"query": "hours"})
        lease = await bus.claim("worker")
        self.assertEqual(task, lease.task)
        event = await bus.complete(lease, {"answer": "open"})
        self.assertEqual("complete", event.kind)
        self.assertIsNone(await bus.claim("worker"))

    async def test_empty_claim_without_timeout_returns_none(self):
        self.assertIsNone(await SwarmBus().claim("worker"))

    async def test_claim_timeout(self):
        with self.assertRaises(TimeoutError):
            await SwarmBus().claim("worker", timeout=0.01)

    async def test_expired_lease_requeued(self):
        now = [0.0]
        bus = SwarmBus(clock=lambda: now[0])
        task = await bus.enqueue("planner", "task", {})
        first = await bus.claim("one", duration=2)
        now[0] = 3
        second = await bus.claim("two", duration=2)
        self.assertEqual(task, second.task)
        with self.assertRaises(LeaseLost):
            await bus.complete(first, {})

    async def test_lease_renewal_extends_deadline(self):
        now = [0.0]
        bus = SwarmBus(clock=lambda: now[0])
        await bus.enqueue("planner", "task", {})
        lease = await bus.claim("worker", duration=2)
        now[0] = 1
        renewed = await bus.renew(lease, duration=5)
        now[0] = 3
        self.assertEqual("complete", (await bus.complete(renewed, {})).kind)

    async def test_stale_lease_cannot_renew(self):
        now = [0.0]
        bus = SwarmBus(clock=lambda: now[0])
        await bus.enqueue("planner", "task", {})
        lease = await bus.claim("worker", duration=1)
        now[0] = 2
        with self.assertRaises(LeaseLost):
            await bus.renew(lease)

    async def test_worker_crash_recovery_trace(self):
        now = [0.0]
        bus = SwarmBus(clock=lambda: now[0])
        await bus.enqueue("planner", "task", {})
        await bus.claim("worker-a", duration=1)
        now[0] = 2
        await bus.claim("worker-b", duration=1)
        self.assertIn("requeue", [row["kind"] for row in bus.trace()])

    async def test_attempt_limit_dead_letters(self):
        now = [0.0]
        bus = SwarmBus(clock=lambda: now[0], max_attempts=1)
        await bus.enqueue("planner", "task", {})
        await bus.claim("worker", duration=1)
        now[0] = 2
        with self.assertRaises(TimeoutError):
            await bus.claim("worker", timeout=0.01)
        self.assertIn("dead-letter", [row["kind"] for row in bus.trace()])

    async def test_task_queue_capacity(self):
        bus = SwarmBus(task_capacity=1)
        await bus.enqueue("planner", "a", {})
        with self.assertRaises(Backpressure):
            await bus.enqueue("planner", "b", {})

    async def test_renew_fences_previous_lease_instance(self):
        bus = SwarmBus()
        await bus.enqueue("planner", "task", {})
        old = await bus.claim("worker")
        new = await bus.renew(old)
        with self.assertRaises(LeaseLost):
            await bus.complete(old, {})
        await bus.complete(new, {})

    async def test_complete_removes_task_from_capacity(self):
        bus = SwarmBus(task_capacity=1)
        await bus.enqueue("planner", "a", {})
        lease = await bus.claim("worker")
        await bus.complete(lease, {})
        await bus.enqueue("planner", "b", {})

    async def test_repeated_topic_circuit_breaker(self):
        bus = SwarmBus(topic_repetitions=2)
        first = await bus.publish("agent", "loop", {})
        second = await bus.publish("agent", "loop", {}, parents=(first.identifier,))
        with self.assertRaises(CircuitOpen):
            await bus.publish("agent", "loop", {}, parents=(second.identifier,))

    async def test_circuit_break_records_event(self):
        bus = SwarmBus(topic_repetitions=1)
        event = await bus.publish("agent", "loop", {})
        with self.assertRaises(CircuitOpen):
            await bus.publish("agent", "loop", {}, parents=(event.identifier,))
        self.assertEqual("circuit-open", bus.trace()[-1]["kind"])

    async def test_causal_depth_breaker(self):
        bus = SwarmBus(max_depth=2)
        first = await bus.publish("a", "one", {})
        second = await bus.publish("b", "two", {}, parents=(first.identifier,))
        with self.assertRaises(CircuitOpen):
            await bus.publish("c", "three", {}, parents=(second.identifier,))

    async def test_invalid_actor_rejected(self):
        with self.assertRaises(ValueError):
            await SwarmBus().publish("../oops", "topic", {})

    async def test_invalid_task_duration_rejected(self):
        with self.assertRaises(ValueError):
            await SwarmBus().claim("worker", duration=float("inf"))

    async def test_subscription_queue_capacity_validated(self):
        with self.assertRaises(ValueError):
            await SwarmBus().subscribe("worker", "topic", capacity=0)

    async def test_explicit_waiting_publisher_unblocks(self):
        bus = SwarmBus()
        await bus.subscribe("worker", "topic", capacity=1)
        await bus.publish("writer", "topic", {"n": 1})
        publisher = asyncio.create_task(bus.publish("writer", "topic", {"n": 2}, timeout=1))
        await asyncio.sleep(0)
        await bus.receive("worker", "topic")
        self.assertEqual({"n": 2}, (await publisher).payload)


if __name__ == "__main__":
    unittest.main()
