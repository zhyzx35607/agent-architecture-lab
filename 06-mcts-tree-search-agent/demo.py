"""Search a deterministic garden route problem without a model or network."""

import argparse
from pathlib import Path
import sys

from mcts import Search
from mock import RouteProblem


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--svg", type=Path)
    args = parser.parse_args()
    search = Search(RouteProblem(), "garden").run(48)
    print(search.to_ascii())
    print("Best route:", " -> ".join(node.state for node in search.best_path()))
    if args.json:
        args.json.write_text(search.to_json(), encoding="utf-8")
    if args.svg:
        args.svg.write_text(search.to_svg(), encoding="utf-8")
    if args.trace:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from shared_sdk.trace import write_trace

        events = [{"kind": "tree_node", "label": row["state"], "data": row} for row in search.tree_rows()]
        events.extend(
            {"kind": "prune", "label": f"Pruned {edge['action']}", "data": edge}
            for edge in search.pruned
        )
        events.append({
            "kind": "best_path",
            "label": "Best route",
            "data": {"path": [str(node.id) for node in search.best_path()]},
        })
        write_trace(args.trace, "06-mcts-tree-search-agent", events)


if __name__ == "__main__":
    main()
