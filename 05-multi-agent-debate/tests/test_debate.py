import math
import unittest

from debate import Ballot, Critic, Debate, Juror, Proposal, Proposer
from mock import make_debate


def candidate(name, evidence=(), on_history=None):
    def propose(topic, history):
        if on_history is not None:
            on_history(history)
        return Proposal(name, f"Claim from {name} on {topic}", evidence)

    return Proposer(name, propose, lambda proposal, objection: f"Reply from {name}")


def fixed_critic(name="critic", issue="What about costs?"):
    return Critic(name, lambda proposal, topic: issue)


def juror(name, favorite, confidence=1.0):
    return Juror(name, lambda left, right, replies: Ballot(
        (left.author == favorite) - (right.author == favorite), confidence,
    ))


def simple(**options):
    participants = options.pop("participants", (candidate("alpha"), candidate("beta")))
    critics = options.pop("critics", (fixed_critic(),))
    jury = options.pop("jury", (juror("judge", "beta"),))
    return Debate(participants, critics, jury, **options)


class BallotTests(unittest.TestCase):
    def test_full_weight(self):
        self.assertEqual(Ballot(1, 1).weighted(), 1)

    def test_weight_reduces_influence(self):
        self.assertAlmostEqual(Ballot(-0.4, 0.5).weighted(), -0.2)

    def test_zero_confidence_abstains(self):
        self.assertEqual(Ballot(1, 0).weighted(), 0)

    def test_non_finite_preference_is_rejected(self):
        with self.assertRaises(ValueError):
            Ballot(math.nan, 1).weighted()

    def test_preference_outside_interval_is_rejected(self):
        with self.assertRaises(ValueError):
            Ballot(-1.01, 1).weighted()

    def test_non_finite_confidence_is_rejected(self):
        with self.assertRaises(ValueError):
            Ballot(0, math.inf).weighted()

    def test_confidence_outside_interval_is_rejected(self):
        with self.assertRaises(ValueError):
            Ballot(0, 2).weighted()


class DebateProtocolTests(unittest.TestCase):
    def test_mock_is_deterministic(self):
        self.assertEqual(make_debate().run("garden"), make_debate().run("garden"))

    def test_mock_winner(self):
        self.assertEqual(make_debate().run("garden").winner, "mulch")

    def test_phase_order(self):
        verdict = simple().run("topic")
        self.assertEqual(
            [event["kind"] for event in verdict.events if event["round"] == 1],
            ["proposal", "proposal", "critique", "critique", "cross_examination",
             "cross_examination", "pairwise_vote", "jury_round"],
        )

    def test_critics_review_each_proposal(self):
        events = make_debate().run("garden").events
        reviews = { (event["actor"], event["target"]) for event in events
                    if event["round"] == 1 and event["kind"] == "critique" }
        self.assertEqual(reviews, {(critic, author) for critic in ("cost", "reliability")
                                   for author in ("drip", "hand", "mulch")})

    def test_cross_examination_preserves_disagreement_sources(self):
        events = simple().run("topic").events
        reply = next(event for event in events if event["kind"] == "cross_examination")
        self.assertEqual((reply["actor"], reply["critic"], reply["issue"], reply["answer"]),
                         ("alpha", "critic", "What about costs?", "Reply from alpha"))

    def test_each_proposer_sees_only_own_history(self):
        alpha, beta = [], []
        simple(participants=(candidate("alpha", on_history=alpha.append),
                             candidate("beta", on_history=beta.append))).run("topic")
        self.assertEqual(alpha[0], ())
        self.assertEqual(beta[0], ())
        self.assertEqual([reply.objection.target for reply in alpha[1]], ["alpha"])
        self.assertEqual([reply.objection.target for reply in beta[1]], ["beta"])

    def test_juror_receives_mirrored_presentations_and_replies(self):
        calls = []

        def compare(left, right, replies):
            calls.append((left.author, right.author, tuple(reply.objection.target for reply in replies)))
            return Ballot(1, 1)

        simple(jury=(Juror("judge", compare),), stable_rounds=1, max_rounds=1).run("topic")
        self.assertEqual(calls, [("alpha", "beta", ("alpha", "beta")), ("beta", "alpha", ("alpha", "beta"))])

    def test_first_position_bias_cancels(self):
        verdict = simple(jury=(Juror("judge", lambda *args: Ballot(1, 0.7)),)).run("topic")
        self.assertEqual(verdict.ranking, (("alpha", 0), ("beta", 0)))
        self.assertFalse(verdict.converged)

    def test_second_position_bias_cancels(self):
        verdict = simple(jury=(Juror("judge", lambda *args: Ballot(-1, 0.7)),)).run("topic")
        self.assertEqual(verdict.ranking, (("alpha", 0), ("beta", 0)))

    def test_confidence_can_outweigh_vote_count(self):
        jury = (juror("a", "alpha", 0.9), juror("b", "beta", 0.2), juror("c", "beta", 0.3))
        self.assertEqual(simple(jury=jury).run("topic").winner, "alpha")

    def test_pairwise_scores_use_both_confidences(self):
        jury = (Juror("judge", lambda left, right, replies: Ballot(
            1, 0.7 if left.author == "beta" else 0.3,
        )),)
        verdict = simple(jury=jury).run("topic")
        self.assertEqual(verdict.winner, "beta")
        self.assertAlmostEqual(verdict.ranking[0][1], 0.2)

    def test_participant_order_does_not_change_ranking(self):
        self.assertEqual(simple().run("topic").ranking,
                         simple(participants=(candidate("beta"), candidate("alpha"))).run("topic").ranking)

    def test_stable_winner_ends_debate_early(self):
        verdict = simple(max_rounds=7, stable_rounds=3).run("topic")
        self.assertEqual(verdict.rounds, 3)
        self.assertTrue(verdict.converged)

    def test_winner_change_resets_stability(self):
        calls = 0

        def compare(left, right, replies):
            nonlocal calls
            favorite = "alpha" if calls < 2 else "beta"
            calls += 1
            return Ballot(1 if left.author == favorite else -1, 1)

        verdict = simple(jury=(Juror("judge", compare),)).run("topic")
        self.assertEqual((verdict.winner, verdict.rounds), ("beta", 3))

    def test_insufficient_margin_uses_round_cap(self):
        verdict = simple(jury=(juror("judge", "beta", 0.01),), max_rounds=3).run("topic")
        self.assertEqual(verdict.rounds, 3)
        self.assertFalse(verdict.converged)

    def test_final_synthesis_cites_winning_evidence(self):
        verdict = simple(participants=(candidate("alpha"), candidate("beta", ("Trial results",)))).run("topic")
        self.assertIn("Trial results", verdict.synthesis)
        self.assertIn("critic: What about costs?", verdict.synthesis)
        self.assertEqual(verdict.events[-1]["kind"], "synthesis")

    def test_no_evidence_remains_explicit(self):
        self.assertIn("Evidence: none", simple().run("topic").synthesis)

    def test_new_run_does_not_carry_debate_history(self):
        debate = simple()
        self.assertEqual(debate.run("topic"), debate.run("topic"))


class DebateBoundaryTests(unittest.TestCase):
    def test_proposer_cannot_spoof_registered_author(self):
        spoof = Proposer("imposter", lambda topic, history: Proposal("beta", "spoof", ()), lambda *args: "reply")
        with self.assertRaisesRegex(ValueError, "registered proposer"):
            simple(participants=(spoof, candidate("beta"))).run("topic")

    def test_empty_topic_is_rejected(self):
        with self.assertRaises(ValueError):
            simple().run("  ")

    def test_oversize_topic_is_rejected(self):
        with self.assertRaises(ValueError):
            simple().run("a" * 4097)

    def test_evidence_count_is_bounded(self):
        with self.assertRaisesRegex(ValueError, "at most"):
            simple(participants=(candidate("alpha", ("x",) * 17), candidate("beta"))).run("topic")

    def test_critic_cannot_emit_oversize_issue(self):
        with self.assertRaises(ValueError):
            simple(critics=(fixed_critic(issue="x" * 5000),)).run("topic")

    def test_blank_response_is_rejected(self):
        blank = Proposer("alpha", lambda *args: Proposal("alpha", "claim", ()), lambda *args: "")
        with self.assertRaises(ValueError):
            simple(participants=(blank, candidate("beta"))).run("topic")

    def test_invalid_juror_ballot_stops_debate(self):
        with self.assertRaises(ValueError):
            simple(jury=(Juror("judge", lambda *args: Ballot(2, 1)),)).run("topic")

    def test_participant_ids_must_be_unique_across_roles(self):
        with self.assertRaisesRegex(ValueError, "unique"):
            simple(critics=(fixed_critic(name="alpha"),))

    def test_missing_critics_is_rejected(self):
        with self.assertRaises(ValueError):
            simple(critics=())

    def test_missing_jury_is_rejected(self):
        with self.assertRaises(ValueError):
            simple(jury=())

    def test_single_proposer_is_rejected(self):
        with self.assertRaises(ValueError):
            simple(participants=(candidate("alpha"),))

    def test_rounds_are_bounded(self):
        with self.assertRaises(ValueError):
            simple(max_rounds=21)

    def test_no_impossible_convergence_setting(self):
        with self.assertRaises(ValueError):
            simple(stable_rounds=2, max_rounds=1)

    def test_margin_must_be_positive(self):
        with self.assertRaises(ValueError):
            simple(min_margin=0)


if __name__ == "__main__":
    unittest.main()
