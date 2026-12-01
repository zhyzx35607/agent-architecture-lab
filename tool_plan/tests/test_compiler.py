import unittest

from tool_plan import CompileError, compile_plan


class ToolPlanCompilerTests(unittest.TestCase):
    def test_schedule_is_stable_and_groups_ready_tools(self):
        plan = {
            "version": 1,
            "tools": [
                {
                    "id": "join",
                    "inputs": {"left": {"type": "string", "from": "fetch.text"}},
                    "outputs": {"result": "string"},
                    "depends_on": ["fetch"],
                },
                {"id": "audit", "outputs": {"ok": "boolean"}},
                {"id": "fetch", "outputs": {"text": "string"}},
            ],
        }
        first = compile_plan(plan).to_dict()
        second = compile_plan(plan).to_dict()
        self.assertEqual(first, second)
        self.assertEqual(first["waves"], [["audit", "fetch"], ["join"]])

    def test_rejects_graph_and_static_contract_errors_with_paths(self):
        invalid_plans = [
            (
                {"version": 1, "tools": [{"id": "a", "depends_on": ["missing"]}]},
                "missing_dependency",
            ),
            (
                {
                    "version": 1,
                    "tools": [
                        {"id": "a", "depends_on": ["b"]},
                        {"id": "b", "depends_on": ["a"]},
                    ],
                },
                "dependency_cycle",
            ),
            (
                {
                    "version": 1,
                    "tools": [
                        {"id": "source", "outputs": {"value": "string"}},
                        {
                            "id": "sink",
                            "inputs": {
                                "value": {"type": "integer", "from": "source.value"}
                            },
                        },
                    ],
                },
                "type_mismatch",
            ),
            (
                {
                    "version": 1,
                    "tools": [
                        {"id": "source", "outputs": {"value": "string"}},
                        {"id": "other", "outputs": {"value": "string"}},
                        {
                            "id": "sink",
                            "inputs": {"value": {"type": "string", "from": "value"}},
                        },
                    ],
                },
                "ambiguous_producer",
            ),
        ]
        for plan, expected in invalid_plans:
            with self.subTest(code=expected), self.assertRaises(CompileError) as caught:
                compile_plan(plan)
            diagnostic = next(
                d for d in caught.exception.diagnostics if d["code"] == expected
            )
            self.assertTrue(diagnostic["path"])

    def test_capabilities_fail_before_execution(self):
        plan = {
            "version": 1,
            "tools": [{"id": "network", "requires": ["network.read"]}],
        }
        with self.assertRaises(CompileError) as caught:
            compile_plan(plan)
        diagnostic = next(
            d for d in caught.exception.diagnostics if d["code"] == "missing_capability"
        )
        self.assertIn("network.read", diagnostic["message"])
        self.assertEqual(
            compile_plan(plan, capabilities=("network.read",)).to_dict()["waves"],
            [["network"]],
        )


if __name__ == "__main__":
    unittest.main()
