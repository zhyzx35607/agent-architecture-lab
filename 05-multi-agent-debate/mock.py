"""Offline participants for evaluating proposals about a community garden."""

from debate import Ballot, Critic, Debate, Juror, Proposal, Proposer


def make_debate(**options) -> Debate:
    def propose(name, claim, evidence):
        return Proposer(
            name,
            lambda topic, history: Proposal(
                name, claim, (*evidence, *(("Prior concerns documented",) if history else ())),
            ),
            lambda proposal, objection: f"Record '{objection.issue}' for the weekly review.",
        )

    def compare(left, right, replies):
        difference = (len(left.evidence) - len(right.evidence)) / 4
        return Ballot(difference, 0.9)

    return Debate(
        (
            propose("drip", "Use drip irrigation", ("Lower evaporation", "Scheduled operation")),
            propose("hand", "Water by hand", ("Low setup cost",)),
            propose("mulch", "Start with mulch and weekly hand watering", ("Shaded soil", "Simple maintenance", "Water retention")),
        ),
        (
            Critic("cost", lambda proposal, topic: "Account for the full-season cost"),
            Critic("reliability", lambda proposal, topic: "Plan for volunteer absences"),
        ),
        (
            Juror("evidence", compare),
            Juror("position_check", lambda left, right, replies: Ballot(0.25, 0.9)),
        ),
        **options,
    )
