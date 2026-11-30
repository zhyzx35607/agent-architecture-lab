import json
import math
import threading
import unittest
from xml.etree import ElementTree

from mcts import Node, Search, ucb1
from mock import RouteProblem


class UcbTests(unittest.TestCase):
    def test_unvisited_child_has_infinite_priority(self):
        self.assertEqual(ucb1(Node(0, "start"), 1, 1, 1), math.inf)

    def test_exploitation_term_is_reward_mean(self):
        node = Node(0, "start", visits=4, reward_sum=3)
        self.assertEqual(ucb1(node, 20, 0, 1), 0.75)

    def test_exploration_uses_parent_visits(self):
        node = Node(0, "start", visits=2, reward_sum=1)
        self.assertAlmostEqual(ucb1(node, 10, 2, 1), 0.5 + 2 * math.sqrt(math.log(10) / 2))

    def test_virtual_loss_reduces_priority(self):
        node = Node(0, "start", visits=4, reward_sum=3)
        before = ucb1(node, 20, 1, 1)
        node.virtual_visits = 1
        self.assertLess(ucb1(node, 20, 1, 1), before)

    def test_unfinished_visit_is_reserved(self):
        node = Node(0, "start", virtual_visits=1)
        self.assertEqual(ucb1(node, 1, 0, 1), -1)

    def test_zero_parent_visits_are_safe(self):
        node = Node(0, "start", visits=1, reward_sum=0.5)
        self.assertEqual(ucb1(node, 0, 1, 1), 0.5)


class SearchTests(unittest.TestCase):
    def test_mock_best_path(self):
        search = Search(RouteProblem(), "garden").run(48)
        self.assertEqual([node.state for node in search.best_path()], ["garden", "orchard", "lookout"])

    def test_deterministic_replay(self):
        self.assertEqual(Search(RouteProblem(), "garden").run(49).to_json(),
                         Search(RouteProblem(), "garden").run(49).to_json())

    def test_process_rejection_is_audited(self):
        search = Search(RouteProblem(), "garden").run(24)
        self.assertIn({"parent": 0, "action": "a bridge", "state": "bridge", "reason": "process rejected"},
                      search.pruned)
        self.assertNotIn("bridge", [node.state for node in search.nodes])

    def test_cycle_is_pruned(self):
        search = Search(RouteProblem(), "garden").run(24)
        self.assertTrue(any(row["state"] == "garden" and row["reason"] == "cycle" for row in search.pruned))

    def test_blocked_branch_cannot_win_on_nominal_reward(self):
        problem = RouteProblem(edges={"start": {"a": "unsafe", "b": "safe"}},
                               values={"unsafe": 1, "safe": 0.4},
                               blocked=frozenset({("start", "a", "unsafe")}))
        self.assertEqual(Search(problem, "start").run(8).best_path()[-1].state, "safe")

    def test_self_loop_by_itself_exhausts_root(self):
        problem = RouteProblem(edges={"start": {"loop": "start"}}, blocked=frozenset())
        search = Search(problem, "start").run(20)
        self.assertTrue(search.root.exhausted)
        self.assertEqual(search.completed_batches, [])
        self.assertEqual(search.best_path(), (search.root,))

    def test_dead_branch_backtracks_to_valid_sibling(self):
        problem = RouteProblem(edges={"start": {"a": "loop", "b": "safe"}, "loop": {"back": "start"}},
                               values={"loop": 1, "safe": 0.1}, blocked=frozenset())
        search = Search(problem, "start").run(12)
        self.assertTrue(search.root.children[0].exhausted)
        self.assertEqual(search.best_path()[-1].state, "safe")

    def test_terminal_root_is_valid(self):
        problem = RouteProblem(edges={}, values={"start": 0.75})
        search = Search(problem, "start").run(9)
        self.assertEqual(search.root.visits, 9)
        self.assertEqual(search.root.mean, 0.75)

    def test_depth_prunes_distant_states(self):
        search = Search(RouteProblem(), "garden", depth=1).run(32)
        self.assertTrue(all(len(node.line()) <= 2 for node in search.nodes))

    def test_single_iteration_budget(self):
        search = Search(RouteProblem(), "garden").run(1)
        self.assertEqual(search.root.visits, 1)
        self.assertEqual(search.completed_batches, [1])

    def test_batches_respect_iteration_budget(self):
        search = Search(RouteProblem(), "garden", batch_size=3).run(19)
        self.assertEqual(sum(search.completed_batches), 19)
        self.assertTrue(all(1 <= size <= 3 for size in search.completed_batches))

    def test_batches_run_on_concurrent_workers(self):
        barrier = threading.Barrier(2)

        class ParallelProblem(RouteProblem):
            def reward(self, state):
                barrier.wait(timeout=5)
                return 0.5

        problem = ParallelProblem(edges={"start": {"a": "left", "b": "right"}}, blocked=frozenset())
        search = Search(problem, "start", batch_size=2).run(2)
        self.assertEqual(search.completed_batches, [2])
        self.assertEqual([node.visits for node in search.root.children], [1, 1])

    def test_threads_release_virtual_reservations(self):
        search = Search(RouteProblem(), "garden").run(16)
        self.assertTrue(all(node.virtual_visits == 0 and not node.pending for node in search.nodes))

    def test_propagates_terminal_reward_to_ancestors(self):
        problem = RouteProblem(edges={"start": {"walk": "fork"}, "fork": {"walk": "end"}},
                               values={"end": 1}, blocked=frozenset())
        search = Search(problem, "start").run(3)
        self.assertEqual([node.visits for node in search.nodes], [3, 3, 2])
        self.assertEqual([node.mean for node in search.nodes], [1, 1, 1])

    def test_search_can_be_resumed(self):
        search = Search(RouteProblem(), "garden").run(8)
        self.assertIs(search.run(4), search)
        self.assertEqual(search.root.visits, 12)

    def test_rejected_rollout_can_recover_through_sibling(self):
        problem = RouteProblem(
            edges={"start": {"enter": "fork"}, "fork": {"a": "loop", "b": "end"}, "loop": {"back": "start"}},
            values={"end": 0.9, "loop": 1}, blocked=frozenset(),
        )
        search = Search(problem, "start").run(12)
        self.assertEqual([node.state for node in search.best_path()], ["start", "fork", "end"])

    def test_duplicate_state_from_separate_parents_is_allowed(self):
        problem = RouteProblem(edges={"start": {"a": "left", "b": "right"},
                                      "left": {"x": "end"}, "right": {"y": "end"}},
                               values={"end": 1}, blocked=frozenset())
        search = Search(problem, "start").run(24)
        self.assertEqual({node.parent.state for node in search.nodes if node.state == "end"}, {"left", "right"})


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.search = Search(RouteProblem(), "garden").run(24)

    def test_json_preserves_parent_links_in_creation_order(self):
        rows = json.loads(self.search.to_json())["nodes"]
        seen = set()
        for row in rows:
            if row["parent"] is not None:
                self.assertIn(row["parent"], seen)
            seen.add(row["id"])
        self.assertEqual(len(seen), len(rows))

    def test_json_contains_best_path(self):
        payload = json.loads(self.search.to_json())
        self.assertEqual(payload["best_path"], [str(node.id) for node in self.search.best_path()])

    def test_json_contains_pruning_provenance(self):
        self.assertEqual(json.loads(self.search.to_json())["pruned"], self.search.pruned)

    def test_ascii_contains_root_and_child_connectors(self):
        lines = self.search.to_ascii().splitlines()
        self.assertTrue(lines[0].startswith("garden [24"))
        self.assertTrue(any(line.startswith("|--") for line in lines))
        self.assertEqual(len(lines), len(self.search.nodes))

    def test_svg_has_an_edge_for_each_non_root_node(self):
        svg = ElementTree.fromstring(self.search.to_svg())
        self.assertEqual(len(svg.findall("{*}path")), len(self.search.nodes) - 1)

    def test_svg_treats_markup_as_data(self):
        label = "<script>hello & goodbye</script>"
        svg = ElementTree.fromstring(Search(RouteProblem(edges={}), label).run(1).to_svg())
        self.assertIsNone(svg.find("{*}script"))
        self.assertTrue(svg.find("{*}text").text.startswith(label))


class BoundaryTests(unittest.TestCase):
    def test_control_characters_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Control"):
            Search(RouteProblem(), "a\x1b[32m")

    def test_blank_root_state_is_rejected(self):
        with self.assertRaises(ValueError):
            Search(RouteProblem(), " ")

    def test_control_characters_in_child_state_are_rejected(self):
        problem = RouteProblem(edges={"start": {"a": "line\nfeed"}}, blocked=frozenset())
        with self.assertRaisesRegex(ValueError, "Control"):
            Search(problem, "start").run(2)

    def test_limits_action_fanout(self):
        problem = RouteProblem(edges={"start": {str(i): str(i) for i in range(129)}})
        with self.assertRaisesRegex(ValueError, "128"):
            Search(problem, "start").run(2)

    def test_invalid_reward_releases_reservations(self):
        problem = RouteProblem(edges={"start": {"a": "bad"}}, values={"bad": math.nan}, blocked=frozenset())
        search = Search(problem, "start")
        with self.assertRaisesRegex(ValueError, "Reward"):
            search.run(4)
        self.assertTrue(all(node.virtual_visits == 0 and not node.pending for node in search.nodes))

    def test_rollout_checks_process_validator(self):
        problem = RouteProblem(edges={"start": {"a": "middle"}, "middle": {"b": "bad"}},
                               values={"bad": 1}, blocked=frozenset({("middle", "b", "bad")}))
        search = Search(problem, "start").run(7)
        self.assertEqual(search.root.reward_sum, 0)
        self.assertEqual(search.pruned[-1]["reason"], "process rejected")

    def test_reservation_failure_releases_prior_batch_nodes(self):
        class FailingProblem(RouteProblem):
            def verify(self, source, action, target):
                if target == "bad":
                    raise RuntimeError("validator failed")
                return True

        problem = FailingProblem(edges={"start": {"a": "safe", "b": "bad"}})
        search = Search(problem, "start")
        with self.assertRaisesRegex(RuntimeError, "validator"):
            search.run(4)
        self.assertTrue(all(node.virtual_visits == 0 and not node.pending for node in search.nodes))

    def test_depth_must_be_positive(self):
        with self.assertRaises(ValueError):
            Search(RouteProblem(), "garden", depth=0)

    def test_batch_size_must_be_bounded(self):
        with self.assertRaises(ValueError):
            Search(RouteProblem(), "garden", batch_size=33)

    def test_iteration_budget_rejects_boolean(self):
        with self.assertRaises(ValueError):
            Search(RouteProblem(), "garden").run(True)

    def test_virtual_loss_cannot_be_negative(self):
        with self.assertRaises(ValueError):
            Search(RouteProblem(), "garden", virtual_loss=-1)

    def test_exploration_must_be_finite(self):
        with self.assertRaises(ValueError):
            Search(RouteProblem(), "garden", exploration=math.inf)


if __name__ == "__main__":
    unittest.main()
