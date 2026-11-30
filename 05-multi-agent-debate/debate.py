"""Deterministic adversarial debate with orientation-balanced jury scoring."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
import math
from collections.abc import Callable, Sequence


@dataclass(frozen=True)
class Proposal:
    author: str
    claim: str
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class Objection:
    critic: str
    target: str
    issue: str


@dataclass(frozen=True)
class Reply:
    objection: Objection
    answer: str


@dataclass(frozen=True)
class Ballot:
    """Preference in [-1, 1], positive for the first proposal."""

    preference: float
    confidence: float

    def weighted(self) -> float:
        if not math.isfinite(self.preference) or not -1 <= self.preference <= 1:
            raise ValueError("Preference must be finite and between -1 and 1")
        if not math.isfinite(self.confidence) or not 0 <= self.confidence <= 1:
            raise ValueError("Confidence must be finite and between 0 and 1")
        return self.preference * self.confidence


@dataclass(frozen=True)
class Verdict:
    winner: str
    rounds: int
    converged: bool
    ranking: tuple[tuple[str, float], ...]
    synthesis: str
    events: tuple[dict, ...]


@dataclass(frozen=True)
class Proposer:
    name: str
    propose: Callable[[str, tuple[Reply, ...]], Proposal]
    respond: Callable[[Proposal, Objection], str]


@dataclass(frozen=True)
class Critic:
    name: str
    review: Callable[[Proposal, str], str]


@dataclass(frozen=True)
class Juror:
    name: str
    compare: Callable[[Proposal, Proposal, tuple[Reply, ...]], Ballot]


def _bounded_text(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError("Debate text must contain between 1 and 4096 characters")
    return value


class Debate:
    def __init__(
        self,
        proposers: Sequence[Proposer],
        critics: Sequence[Critic],
        jurors: Sequence[Juror],
        *,
        max_rounds: int = 5,
        stable_rounds: int = 2,
        min_margin: float = 0.1,
    ):
        if not 2 <= len(proposers) <= 12 or not 1 <= len(critics) <= 12 or not 1 <= len(jurors) <= 12:
            raise ValueError("Use 2–12 proposers, 1–12 critics, and 1–12 jurors")
        names = [role.name for role in (*proposers, *critics, *jurors)]
        if len(set(names)) != len(names):
            raise ValueError("Participant names must be unique")
        for name in names:
            _bounded_text(name)
        if (
            type(max_rounds) is not int or type(stable_rounds) is not int
            or not 1 <= stable_rounds <= max_rounds <= 20
        ):
            raise ValueError("Round limits must satisfy 1 <= stable <= max <= 20")
        if not math.isfinite(min_margin) or not 0 < min_margin <= 2:
            raise ValueError("Minimum margin must be finite and in (0, 2]")
        self.proposers = tuple(proposers)
        self.critics = tuple(critics)
        self.jurors = tuple(jurors)
        self.max_rounds = max_rounds
        self.stable_rounds = stable_rounds
        self.min_margin = min_margin

    def run(self, topic: str) -> Verdict:
        _bounded_text(topic)
        events: list[dict] = []
        history: tuple[Reply, ...] = ()
        previous = None
        stable = 0
        converged = False
        for round_number in range(1, self.max_rounds + 1):
            def record(kind: str, actor: str, **data) -> None:
                events.append({"kind": kind, "actor": actor, "round": round_number, **data})

            proposals: list[Proposal] = []
            for proposer in self.proposers:
                own_history = tuple(reply for reply in history if reply.objection.target == proposer.name)
                proposal = proposer.propose(topic, own_history)
                if proposal.author != proposer.name:
                    raise ValueError("Proposal author does not match its registered proposer")
                if not isinstance(proposal.evidence, tuple) or len(proposal.evidence) > 16:
                    raise ValueError("Evidence must be a tuple of at most 16 entries")
                for item in (proposal.claim, *proposal.evidence):
                    _bounded_text(item)
                proposals.append(proposal)
                record("proposal", proposer.name, claim=proposal.claim, evidence=list(proposal.evidence))

            objections: list[Objection] = []
            for critic in self.critics:
                for proposal in proposals:
                    issue = _bounded_text(critic.review(proposal, topic))
                    objections.append(Objection(critic.name, proposal.author, issue))
                    record("critique", critic.name, target=proposal.author, issue=issue)

            replies: list[Reply] = []
            targets = {proposal.author: (proposer, proposal) for proposer, proposal in zip(self.proposers, proposals)}
            for objection in objections:
                proposer, proposal = targets[objection.target]
                answer = _bounded_text(proposer.respond(proposal, objection))
                replies.append(Reply(objection, answer))
                record("cross_examination", proposer.name, critic=objection.critic, issue=objection.issue, answer=answer)
            history += tuple(replies)

            ranking = self._rank(proposals, tuple(replies), record)
            winner, score = ranking[0]
            margin = score - ranking[1][1]
            record("jury_round", "jury", ranking=[list(row) for row in ranking], margin=margin)
            if margin >= self.min_margin:
                stable = stable + 1 if previous == winner else 1
                previous = winner
            else:
                stable = 0
                previous = None
            if stable >= self.stable_rounds:
                converged = True
                break

        winning_proposal = targets[winner][1]
        unresolved = "; ".join(
            f"{reply.objection.critic}: {reply.objection.issue} → {reply.answer}"
            for reply in replies if reply.objection.target == winner
        )
        evidence = " | ".join(winning_proposal.evidence) or "none"
        synthesis = f"{winning_proposal.claim}\nEvidence: {evidence}\nDisagreements and replies: {unresolved}"
        record("synthesis", "jury", winner=winner, converged=converged, synthesis=synthesis)
        return Verdict(winner, round_number, converged, ranking, synthesis, tuple(events))

    def _rank(self, proposals: list[Proposal], replies: tuple[Reply, ...], record: Callable) -> tuple:
        totals = {proposal.author: 0.0 for proposal in proposals}
        for left, right in combinations(sorted(proposals, key=lambda proposal: proposal.author), 2):
            for juror in self.jurors:
                original = juror.compare(left, right, replies)
                swapped = juror.compare(right, left, replies)
                vote = (original.weighted() - swapped.weighted()) / 2
                totals[left.author] += vote
                totals[right.author] -= vote
                record(
                    "pairwise_vote", juror.name, left=left.author, right=right.author,
                    original=original.preference, original_confidence=original.confidence,
                    swapped=swapped.preference, swapped_confidence=swapped.confidence,
                    vote=vote,
                )
        divisor = len(self.jurors) * (len(proposals) - 1)
        return tuple(sorted(
            ((name, score / divisor) for name, score in totals.items()),
            key=lambda row: (-row[1], row[0]),
        ))
