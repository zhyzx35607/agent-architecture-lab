"""JSON CLI: python -m src.memory_engine (or python -m memory_engine)."""

import argparse
import json
import sys
from datetime import datetime, timezone

from . import MemoryRecord, ingest, preview_consolidation, retrieve


def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Local episodic memory engine")
    parser.add_argument("operation", choices=("ingest", "retrieve", "preview-consolidation"))
    parser.add_argument("fixture", nargs="?", help="JSON input file; stdin when omitted")
    args = parser.parse_args(argv)
    with open(args.fixture, encoding="utf-8") if args.fixture else sys.stdin as stream:
        payload = json.load(stream)
    records = [MemoryRecord.from_dict(item) for item in payload.get("records", [])]
    if args.operation == "ingest":
        result = [record.to_dict() for record in ingest(records, payload["record"])]
    elif args.operation == "retrieve":
        # Deriving the default clock from the fixture keeps repeated runs byte-identical.
        now = payload.get("now")
        if now is None:
            now = max((r.timestamp for r in records), default="1970-01-01T00:00:00+00:00")
        ranked = retrieve(records, payload.get("query", ""), now=now,
                          token_budget=int(payload["token_budget"]),
                          half_life_days=float(payload.get("half_life_days", 30)),
                          max_age_days=payload.get("max_age_days"))
        result = [{"record": item.record.to_dict(), "score": item.score, "token_cost": item.token_cost}
                  for item in ranked]
    else:
        proposals = preview_consolidation(records,
            similarity_threshold=float(payload.get("similarity_threshold", 0.8)),
            max_records=int(payload.get("max_records", 500)),
            max_proposals=int(payload.get("max_proposals", 100)))
        result = [item.to_dict() for item in proposals]
    print(_dump(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
