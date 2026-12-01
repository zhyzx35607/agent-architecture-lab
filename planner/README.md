# Constraint planner

The planner models facts as typed `(predicate, value)` atoms, finite resource capacities, and actions with positive preconditions, add/delete effects, and non-negative resource costs. Search uses uniform-cost best-first expansion, canonical state keys for cycle detection, and a configurable expansion limit. Failure output distinguishes exhausted reachable state space from search-bound exhaustion and includes unmet goals, preconditions, and resources.

Run the tests and deterministic observation/replanning example from the repository root:

```console
python -m unittest discover -s planner/tests -v
python -m planner.cli planner/examples/replan.json
```

Requests contain `initial`, `goal`, and `actions`. `goal.all` requires every atom and each `goal.any` group requires one atom. Action `costs` are resource consumption. The default objective assigns unit cost per action. Set `cost_by_resource` to a resource name to minimize that resource's consumption. `previous_plan` accepts action names and a count of completed actions. Observations replace the known value for their predicate, which lets a false observation invalidate an assumed true fact. The response includes ordered action names, estimated cost, final state, or machine-readable diagnostics.

The repository-wide documented CI command remains `python run_checks.py`.
