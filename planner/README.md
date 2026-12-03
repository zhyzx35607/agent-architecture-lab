# Constraint planner

The planner models facts as typed `(predicate, value)` atoms, finite resource capacities, and actions with positive preconditions, add/delete effects, named resource consumption, and token/tool-call/latency costs. Deterministic bounded best-first search uses canonical state keys for duplicate elimination, optional non-negative heuristic estimates, and an expansion limit. Its verifier independently replays the returned actions and reports the first invalid transition. Failure output distinguishes exhausted search, expansion bounds, and budget infeasibility.

Run the tests and deterministic observation/replanning example from the repository root:

```console
python -m unittest discover -s planner/tests -v
python -m planner.cli planner/examples/replan.json
```

Requests contain `initial`, `goal`, and `actions`. `goal.all` requires every atom and each `goal.any` group requires one atom. Action `costs` are resource consumption; `tokens`, `tool_calls`, and `latency` count against the corresponding optional request `budget` limits. The default objective assigns unit cost per action. Set `cost_by_resource` to a resource name to minimize that resource's consumption. `previous_plan` accepts action names and a count of completed actions. Observations replace the known value for their predicate. The response includes ordered action names, estimated cost, explored states, budget consumption, final state, or machine-readable diagnostics.

Example action and budget fields:

```json
{"budget":{"tokens":1000,"tool_calls":3,"latency":2.5},"actions":[{"name":"search","preconditions":[{"predicate":"query_ready"}],"add":[{"predicate":"found"}],"tokens":120,"tool_calls":1,"latency":0.8}]}
```

Budget-aware execution is available in `execution`. JSONL scenarios can be replayed with `python -m execution.cli planner/examples/execution.jsonl`. Each input line defines initial facts and budget, a goal, actions, optional dependencies, parallelism, and observed outcomes. Output lines record readiness, dispatch, success, failure, blocked dependencies, replanning, and final budget.

The repository-wide documented CI command remains `python run_checks.py`.
