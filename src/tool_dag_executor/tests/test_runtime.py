"""Behavioral tests for validation and bounded DAG execution."""

import asyncio
import unittest

from src.tool_dag_executor import (
    Binding,
    ExecutionError,
    ExecutionPolicy,
    InputPort,
    NodeState,
    OutputPort,
    ToolDAG,
    ToolNode,
    TypeContract,
    execute,
    validate,
)


class ToolDAGTests(unittest.TestCase):
    def test_preflight_reports_missing_binding_type_and_cycle(self):
        integer = TypeContract(int)
        first = ToolNode(
            "first",
            lambda _: {"value": 1},
            outputs=(OutputPort("value", integer),),
            bindings=(Binding.output("input", "second", "value"),),
            inputs=(InputPort("input", integer),),
        )
        second = ToolNode(
            "second",
            lambda _: {"value": 2},
            outputs=(OutputPort("value", integer),),
            bindings=(
                Binding.output("input", "first", "value"),
                Binding.constant("bad", "wrong"),
            ),
            inputs=(
                InputPort("input", integer),
                InputPort("bad", integer),
                InputPort("required", integer),
            ),
        )
        with self.assertRaises(ExecutionError) as caught:
            validate(ToolDAG((first, second)))
        codes = {issue.code for issue in caught.exception.issues}
        self.assertTrue({"cycle", "incompatible_constant", "missing_binding"} <= codes)

    def test_preflight_rejects_nodes_outside_declared_entries(self):
        int_type = TypeContract(int)
        entry = ToolNode(
            "entry",
            lambda _: {"value": 1},
            outputs=(OutputPort("value", int_type),),
        )
        orphan = ToolNode(
            "orphan",
            lambda _: {"value": 2},
            outputs=(OutputPort("value", int_type),),
        )
        with self.assertRaises(ExecutionError) as caught:
            validate(ToolDAG((entry, orphan), entry_nodes=("entry",)))
        self.assertIn("unreachable", {issue.code for issue in caught.exception.issues})

    def test_concurrent_branches_join_and_propagates_tool_failure(self):
        async def scenario():
            running = 0
            peak = 0

            async def branch(inputs):
                nonlocal running, peak
                running += 1
                peak = max(peak, running)
                try:
                    await asyncio.sleep(0.01)
                    if inputs["fail"]:
                        raise RuntimeError("injected failure")
                    return {"value": inputs["value"]}
                finally:
                    running -= 1

            async def join(inputs):
                return {"value": inputs["left"] + inputs["right"]}

            int_type = TypeContract(int)
            bool_type = TypeContract(bool)
            branch_a = ToolNode(
                "a",
                branch,
                inputs=(InputPort("value", int_type), InputPort("fail", bool_type)),
                outputs=(OutputPort("value", int_type),),
                bindings=(
                    Binding.constant("value", 2),
                    Binding.constant("fail", False),
                ),
            )
            branch_b = ToolNode(
                "b",
                branch,
                inputs=(InputPort("value", int_type), InputPort("fail", bool_type)),
                outputs=(OutputPort("value", int_type),),
                bindings=(Binding.constant("value", 3), Binding.constant("fail", True)),
            )
            node_join = ToolNode(
                "join",
                join,
                inputs=(InputPort("left", int_type), InputPort("right", int_type)),
                outputs=(OutputPort("value", int_type),),
                bindings=(
                    Binding.output("left", "a", "value"),
                    Binding.output("right", "b", "value"),
                ),
            )
            unrelated = ToolNode(
                "z",
                branch,
                inputs=(InputPort("value", int_type), InputPort("fail", bool_type)),
                outputs=(OutputPort("value", int_type),),
                bindings=(
                    Binding.constant("value", 4),
                    Binding.constant("fail", False),
                ),
            )
            ledger = await execute(
                ToolDAG(
                    (node_join, unrelated, branch_b, branch_a),
                    ExecutionPolicy(max_concurrency=2),
                )
            )
            self.assertEqual(ledger.nodes["a"].state, NodeState.SUCCEEDED)
            self.assertEqual(ledger.nodes["b"].state, NodeState.FAILED)
            self.assertEqual(ledger.nodes["join"].state, NodeState.DEPENDENCY_FAILED)
            self.assertEqual(ledger.nodes["join"].failed_dependencies, ("b",))
            self.assertEqual(ledger.nodes["z"].state, NodeState.SUCCEEDED)
            self.assertLessEqual(ledger.max_running, 2)
            self.assertEqual(peak, 2)

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
