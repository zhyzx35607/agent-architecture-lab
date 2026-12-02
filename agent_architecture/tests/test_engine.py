import unittest

from agent_architecture.engine import Graph, Task, Tool, simulate


class CapacitySimulationTests(unittest.TestCase):
    def test_fork_join_obeys_dependencies_and_is_seed_deterministic(self):
        graph = Graph((Tool("api", "uniform", (1, 2)),), (
            Task("root", "api"), Task("left", "api", ("root",)),
            Task("right", "api", ("root",)), Task("join", "api", ("left", "right"))))
        first = simulate(graph, 2, seed=31)
        self.assertEqual(first, simulate(graph, 2, seed=31))
        self.assertEqual(first["completed_tasks"], 4)
        self.assertEqual(first["critical_path"][0], "root")
        self.assertEqual(first["critical_path"][-1], "join")
        times = first["task_times"]
        self.assertGreaterEqual(times["left"]["started_at"], times["root"]["finished_at"])
        self.assertGreaterEqual(times["right"]["started_at"], times["root"]["finished_at"])
        self.assertGreaterEqual(times["join"]["started_at"],
                                max(times["left"]["finished_at"], times["right"]["finished_at"]))

    def test_contention_respects_pool_and_tool_limits(self):
        graph = Graph((Tool("shared", "constant", (1,), concurrency=1),),
                      tuple(Task(f"t{i}", "shared") for i in range(8)))
        result = simulate(graph, workers=5)
        self.assertEqual(result["peak_concurrency"], 1)
        self.assertEqual(result["makespan"], 8)
        self.assertAlmostEqual(result["tools"]["shared"]["utilization"], 1.0)
        self.assertEqual(result, simulate(graph, workers=5))

    def test_validation_deadline_and_retry_configuration(self):
        with self.assertRaisesRegex(ValueError, "acyclic"):
            Graph((Tool("x"),), (Task("a", "x", ("b",)), Task("b", "x", ("a",))))
        with self.assertRaisesRegex(ValueError, "dependency"):
            Graph((Tool("x"),), (Task("a", "x", ("missing",)),))
        with self.assertRaisesRegex(ValueError, "lower bound"):
            Tool("x", "uniform", (2, 1))
        with self.assertRaisesRegex(ValueError, "concurrency"):
            Tool("x", concurrency=0)
        graph = Graph((Tool("x"),), (Task("a", "x"),))
        self.assertTrue(simulate(graph, 1, deadline=0.5)["deadline_missed"])
        self.assertEqual(simulate(graph, 1, retries=3, retry_probability=0)["retries"], 0)
        retried = simulate(graph, 1, retries=2, retry_probability=1)
        self.assertEqual(retried["retries"], 2)
        self.assertEqual(retried["makespan"], 3)


if __name__ == "__main__":
    unittest.main()
