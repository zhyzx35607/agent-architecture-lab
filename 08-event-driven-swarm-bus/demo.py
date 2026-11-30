import argparse
import asyncio
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shared_sdk.trace import write_trace

from swarm_bus import SwarmBus


async def run():
    bus = SwarmBus()
    await bus.subscribe("researcher", "find")
    request = await bus.publish("coordinator", "find", {"query": "museum hours"})
    received = await bus.receive("researcher", "find")
    task = await bus.enqueue("coordinator", "summarize", {"source": received.payload["query"]},
                             parents=(request.identifier,))
    lease = await bus.claim("writer")
    completion = await bus.complete(lease, {"summary": "Open daily at ten"})
    print("Event-driven swarm demo")
    print(f"Worker {received.actor} received {received.payload['query']}")
    print(f"Task {task} completed by {completion.actor}: {completion.payload['summary']}")
    return bus.trace()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    events = asyncio.run(run())
    if args.trace:
        write_trace(args.trace, "08-event-driven-swarm-bus", events)


if __name__ == "__main__":
    main()
