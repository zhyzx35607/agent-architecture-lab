"""Deterministic, bounded episodic memory ranking and consolidation."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import math
import re
from typing import Iterable, Sequence


@dataclass(frozen=True, slots=True)
class SourceReference:
    source_id: str
    uri: str = ""
    excerpt: str = ""


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    record_id: str
    content: str
    timestamp: str
    salience: float = 0.5
    sources: tuple[SourceReference, ...] = ()
    contradiction_links: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.record_id or not self.content.strip():
            raise ValueError("record_id and non-empty content are required")
        try:
            parsed = datetime.fromisoformat(self.timestamp.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("timestamp must be ISO-8601") from exc
        if parsed.tzinfo is None:
            raise ValueError("timestamp must include a timezone")
        if not math.isfinite(self.salience) or not 0 <= self.salience <= 1:
            raise ValueError("salience must be between 0 and 1")

    def to_dict(self) -> dict:
        value = asdict(self)
        value["sources"] = [asdict(source) for source in self.sources]
        return value

    @classmethod
    def from_dict(cls, value: dict) -> "MemoryRecord":
        return cls(record_id=value["record_id"], content=value["content"],
                   timestamp=value["timestamp"], salience=float(value.get("salience", .5)),
                   sources=tuple(SourceReference(**s) for s in value.get("sources", ())),
                   contradiction_links=tuple(value.get("contradiction_links", ())),
                   tags=tuple(value.get("tags", ())))


@dataclass(frozen=True, slots=True)
class RankedMemory:
    record: MemoryRecord
    score: float
    token_cost: int


@dataclass(frozen=True, slots=True)
class MergeProposal:
    record_ids: tuple[str, ...]
    content: str
    sources: tuple[SourceReference, ...]
    contradiction_links: tuple[str, ...]

    def to_dict(self) -> dict:
        return {"record_ids": list(self.record_ids), "content": self.content,
                "sources": [asdict(s) for s in self.sources],
                "contradiction_links": list(self.contradiction_links)}


_WORD = re.compile(r"[\w'-]+", re.UNICODE)


def estimate_tokens(text: str) -> int:
    """Stable conservative local estimate (one token per word/punctuation unit)."""
    return max(1, len(_WORD.findall(text)))


def _terms(text: str) -> set[str]:
    return {w.casefold() for w in _WORD.findall(text) if len(w) > 1}


def _timestamp(record: MemoryRecord) -> datetime:
    return datetime.fromisoformat(record.timestamp.replace("Z", "+00:00")).astimezone(timezone.utc)


def rank_memories(records: Iterable[MemoryRecord], query: str, *, now: str,
                  token_budget: int, half_life_days: float = 30.0,
                  max_age_days: float | None = None) -> list[RankedMemory]:
    """Rank by lexical overlap, exponential recency, and salience; greedily fit budget.

    Ties are broken by record id. Records outside max_age_days are excluded.
    """
    if token_budget < 0 or half_life_days <= 0:
        raise ValueError("token_budget must be nonnegative and half_life_days positive")
    reference = datetime.fromisoformat(now.replace("Z", "+00:00"))
    if reference.tzinfo is None:
        raise ValueError("now must include a timezone")
    terms = _terms(query)
    ranked = []
    for record in records:
        age = max(0.0, (reference.astimezone(timezone.utc) - _timestamp(record)).total_seconds() / 86400)
        if max_age_days is not None and age > max_age_days:
            continue
        record_terms = _terms(record.content)
        relevance = len(terms & record_terms) / max(1, len(terms))
        recency = 2 ** (-age / half_life_days)
        score = .55 * relevance + .25 * recency + .20 * record.salience
        cost = estimate_tokens(record.content)
        ranked.append(RankedMemory(record, score, cost))
    ranked.sort(key=lambda item: (-item.score, item.record.record_id))
    selected, used = [], 0
    for item in ranked:
        if used + item.token_cost <= token_budget:
            selected.append(item)
            used += item.token_cost
    return selected


def _similarity(left: str, right: str) -> float:
    a, b = _terms(left), _terms(right)
    return len(a & b) / max(1, len(a | b))


def plan_consolidation(records: Sequence[MemoryRecord], *, similarity_threshold: float = .8,
                       max_records: int = 500, max_proposals: int = 100) -> list[MergeProposal]:
    """Propose compatible near-duplicate groups with source provenance intact.

    Pair comparisons are capped by max_records; contradictions are never grouped.
    """
    if not 0 <= similarity_threshold <= 1 or max_records < 0 or max_proposals < 0:
        raise ValueError("invalid consolidation bounds")
    pool = sorted(records, key=lambda r: r.record_id)[:max_records]
    links = {r.record_id: set(r.contradiction_links) for r in pool}
    proposals: list[MergeProposal] = []
    consumed: set[str] = set()
    for i, first in enumerate(pool):
        if first.record_id in consumed:
            continue
        group = [first]
        for candidate in pool[i + 1:]:
            if candidate.record_id in consumed:
                continue
            ids = {first.record_id, candidate.record_id}
            if (candidate.record_id in links[first.record_id] or first.record_id in links[candidate.record_id]
                    or any(x in links.get(y, set()) for x in ids for y in ids if x != y)):
                continue
            if _similarity(first.content, candidate.content) >= similarity_threshold:
                group.append(candidate)
        if len(group) < 2:
            continue
        group_ids = {r.record_id for r in group}
        if any(other in group_ids for rid in group_ids for other in links.get(rid, set())):
            continue
        content = max(group, key=lambda r: (r.salience, r.timestamp, r.record_id)).content
        sources = tuple(sorted({s for r in group for s in r.sources}, key=lambda s: (s.source_id, s.uri, s.excerpt)))
        contradictions = tuple(sorted({link for r in group for link in r.contradiction_links}))
        proposals.append(MergeProposal(tuple(sorted(group_ids)), content, sources, contradictions))
        consumed.update(group_ids)
        if len(proposals) >= max_proposals:
            break
    return proposals
