import unittest

from planner.engine import (
    Action,
    Atom,
    Budget,
    Goal,
    Plan,
    Planner,
    PlanningError,
    State,
    replan,
    verify_plan,
)


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.ready = Atom("ready")
        self.loaded = Atom("loaded")
        self.done = Atom("done")
        self.actions = (
            Action.create("prepare", [self.ready], [self.loaded], costs={"energy": 1}),
            Action.create("finish", [self.loaded], [self.done], costs={"energy": 1}),
        )

    def test_finds_dependency_order_and_cost(self):
        plan = Planner(self.actions).plan(State.create([self.ready], {"energy": 2}),
                                          Goal(frozenset([self.done])))
        self.assertEqual([action.name for action in plan.actions], ["prepare", "finish"])
        self.assertEqual(plan.cost, 2)

    def test_reports_unsatisfied_and_resource_blockers(self):
        with self.assertRaises(PlanningError) as caught:
            Planner(self.actions).plan(State.create([self.ready], {"energy": 0}),
                                       Goal(frozenset([self.done])))
        self.assertEqual(caught.exception.diagnostics["code"], "unsatisfied_goal")
        self.assertIn("energy", caught.exception.diagnostics["blocked_resources"])

    def test_cycle_detection_terminates(self):
        loop_a = Atom("a")
        loop_b = Atom("b")
        actions = [Action.create("ab", [loop_a], [loop_b]),
                   Action.create("ba", [loop_b], [loop_a])]
        with self.assertRaises(PlanningError) as caught:
            Planner(actions).plan(State.create([loop_a]), Goal(frozenset([Atom("unreachable")])))
        self.assertEqual(caught.exception.diagnostics["expanded"], 2)

    def test_replan_keeps_completed_action_and_uses_observation(self):
        previous = Plan(self.actions, State.create([self.ready, self.loaded]), 2, 0)
        recover = Action.create("recover", [self.ready], [self.loaded])
        revised = replan(Planner((*self.actions, recover)), State.create([self.ready], {"energy": 2}),
                         Goal(frozenset([self.done])), previous, 1, [Atom("loaded", False)])
        self.assertEqual([action.name for action in revised.actions], ["prepare", "recover", "finish"])

    def test_multidimensional_budget_and_replay(self):
        action = Action.create("call", [self.ready], [self.done], tokens=12, tool_calls=1, latency=0.4)
        planner = Planner([action], budget=Budget(tokens=12, tool_calls=1, latency=0.5))
        initial = State.create([self.ready])
        goal = Goal(frozenset([self.done]))
        plan = planner.plan(initial, goal)
        self.assertEqual(plan.consumption, Budget(12, 1, 0.4))
        self.assertTrue(verify_plan(initial, goal, plan.actions)["valid"])
        with self.assertRaises(PlanningError) as caught:
            Planner([action], budget=Budget(tokens=11, tool_calls=1, latency=1)).plan(initial, goal)
        self.assertEqual(caught.exception.diagnostics["code"], "budget_exhausted")
        self.assertIn("tokens", caught.exception.diagnostics["blocked_budgets"])

    def test_verifier_reports_first_invalid_transition(self):
        invalid = Action.create("bad", [self.loaded], [self.done])
        result = verify_plan(State.create([self.ready]), Goal(frozenset([self.done])), [invalid])
        self.assertEqual((result["valid"], result["step"], result["reason"]),
                         (False, 0, "preconditions"))


if __name__ == "__main__":
    unittest.main()
