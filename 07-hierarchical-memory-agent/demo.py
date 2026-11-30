import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shared_sdk.trace import write_trace

from memory_agent import MemoryStore


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    with MemoryStore(actions=("search", "verify", "summarize")) as store:
        memory = store.scope("demo")
        memory.remember("The library opens at nine.", timestamp=1)
        memory.remember("The quiet study room is on floor two.", timestamp=2)
        memory.set_fact("library", "opening", "09:00", effective=1, source="demo fixture")
        memory.record_outcome("hours lookup", ["search", "verify", "summarize"], verified_success=True)
        matches = memory.recall("library opens", now=3)
        print("Hierarchical memory demo")
        for match in matches:
            print(f"Recall {match.score:.3f}: {match.text}")
        print(f"Fact: {memory.facts('library', now=3)['opening'].value}")
        print(f"Verified skill: {memory.skill('hours lookup').actions}")
        events = [
            {"kind": "episode", "label": "Store library opening episode", "data": {"actor": "working-buffer"}},
            {"kind": "retrieval", "label": "Retrieve matching library detail", "data": {"actor": "episodic-log", "count": len(matches)}},
            {"kind": "fact", "label": "Resolve current library fact", "data": {"actor": "semantic-graph"}},
            {"kind": "skill", "label": "Reuse verified lookup strategy", "data": {"actor": "procedural-cache"}},
        ]
        if args.trace:
            write_trace(args.trace, "07-hierarchical-memory-agent", events)


if __name__ == "__main__":
    main()
