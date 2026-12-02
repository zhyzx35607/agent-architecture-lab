"""Bounded, deterministic episodic memory retrieval and consolidation."""

from .core import (
    MemoryRecord,
    MergeProposal,
    RankedMemory,
    SourceReference,
    estimate_tokens,
    plan_consolidation,
    rank_memories,
)


def ingest(records, record):
    """Add or replace one record by id, returning records in stable order."""
    incoming = record if isinstance(record, MemoryRecord) else MemoryRecord.from_dict(record)
    by_id = {item.record_id: item for item in records}
    by_id[incoming.record_id] = incoming
    return sorted(by_id.values(), key=lambda item: item.record_id)


def retrieve(records, query, *, now, token_budget, half_life_days=30, max_age_days=None):
    return rank_memories(records, query, now=now, token_budget=token_budget,
                         half_life_days=half_life_days, max_age_days=max_age_days)


def preview_consolidation(records, *, similarity_threshold=0.8, max_records=500, max_proposals=100):
    return plan_consolidation(records, similarity_threshold=similarity_threshold,
                              max_records=max_records, max_proposals=max_proposals)


__all__ = ["MemoryRecord", "MergeProposal", "RankedMemory", "SourceReference", "estimate_tokens",
           "ingest", "retrieve", "preview_consolidation", "rank_memories", "plan_consolidation"]
