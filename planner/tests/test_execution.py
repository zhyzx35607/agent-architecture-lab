import io
import json
import unittest

from execution.core import ActionStatus, Scheduler, run_scenario, replay_jsonl
from planner.engine import Action, Atom, Goal, Planner, State


class ExecutionTests(unittest.TestCase):
    def test_dependency_failure_blocks_descendants_and_replans(self):
        ready, done, final = Atom("ready"), Atom("done"), Atom("final")
        first = Action.create("first", [ready], [done], costs={"energy": 1})
        second = Action.create("second", [done], [final], costs={"energy": 1})
        rescue = Action.create("rescue", [Atom("action_failed", "first")], [final],
                               costs={"energy": 1})
        actions = (first, second, rescue)
        planner = Planner(actions)
        initial = State.create([ready], {"energy": 3})
        goal = Goal(frozenset([final]))
        plan = planner.plan(initial, goal)
        result = Scheduler(actions, {"second": ["first"]}, 2, {"energy": 3}).run(
            plan, initial, {"first": {"success": False}}, planner, goal)
        self.assertIn(ActionStatus.BLOCKED, [row.status for row in result.records])
        self.assertEqual(result.remaining_budget, (("energy", 2.0),))
        self.assertEqual(result.replans[0]["status"], "planned")

    def test_unexpected_cost_adjusts_resources_and_completion_is_not_rescheduled(self):
        initial_fact, done = Atom("ready"), Atom("done")
        action = Action.create("work", [initial_fact], [done], costs={"energy": 1})
        state = State.create([initial_fact], {"energy": 5})
        plan = Planner([action]).plan(state, Goal(frozenset([done])))
        result = Scheduler([action], {}, 1, {"energy": 5}).run(
            plan, state, {"work": {"cost": {"energy": 3}}})
        self.assertEqual(result.remaining_budget, (("energy", 2.0),))
        self.assertEqual(result.state.resource_map()["energy"], 2)
        self.assertEqual(sum(record.status == ActionStatus.SUCCEEDED for record in result.records), 1)

    def test_parallel_dispatch_and_jsonl_trace(self):
        start = Atom("start")
        a = Action.create("a", [start], [Atom("a_done")], costs={"energy": 1})
        b = Action.create("b", [start], [Atom("b_done")], costs={"energy": 1})
        scenario = {"initial": {"facts": [{"predicate": "start"}], "budget": {"energy": 2}},
                    "goal": [{"predicate": "a_done"}, {"predicate": "b_done"}],
                    "actions": [{"name": action.name,
                                 "preconditions": [{"predicate": "start"}],
                                 "effects": [{"predicate": action.name + "_done"}],
                                 "costs": {"energy": 1}} for action in (a, b)],
                    "parallelism": 2}
        events = run_scenario(scenario)
        self.assertEqual(sum(event.get("status") == "running" for event in events), 2)
        source, destination = io.StringIO(json.dumps(scenario) + "\n"), io.StringIO()
        replay_jsonl(source, destination)
        self.assertTrue(all(json.loads(line) for line in destination.getvalue().splitlines()))


if __name__ == "__main__":
    unittest.main()
