# Interleaving explorer

This package checks bounded finite-state models of small multi-agent tool protocols. Its standard-library JSON format describes finite-domain variables, one program counter per agent, guarded atomic effects, lock ownership, and named safety invariants. The interpreter treats each agent action as one atomic transition. A false guard or unavailable lock blocks that agent at its current program counter.

An expression is a literal, `{"var": "name"}`, or one of `eq`, `ne`, `lt`, `le`, `gt`, `ge`, `and`, `or`, `not`, and `in`. Binary comparisons take two expressions in a list. `and` and `or` take lists, `not` takes one expression, and `in` takes an expression and a list of choices. Every variable update must remain in its declared domain.

Models use this shape:

```json
{
  "name": "budget-race",
  "variables": [
    {"name": "budget", "domain": [0, 1], "initial": 1}
  ],
  "locks": [],
  "agents": [
    {
      "name": "agent-a",
      "actions": [
        {
          "guard": {"ge": [{"var": "budget"}, 1]},
          "effects": [{"op": "add", "var": "budget", "value": -1}]
        }
      ]
    }
  ],
  "invariants": [
    {"name": "budget-nonnegative", "expr": {"ge": [{"var": "budget"}, 0]}}
  ]
}
```

Effects are ordered within an atomic action and use `set`, `add`, `acquire`, or `release`. Lock acquisitions block while another agent owns the lock. Locks are initially free. An agent terminates after its final action or immediately after an action marked `"terminal": true`. A state is successful when every agent has terminated. A deadlock has at least one live agent and no enabled transition.

Run a model or list the included fixtures with:

```console
python -m architecture_backend.interleaving_explorer --help
python -m architecture_backend.interleaving_explorer --model architecture_backend/interleaving_explorer/models/double_spend.json --por
```

Reference exploration is deterministic breadth-first search with canonical state keys and predecessor reconstruction. The optional reducer compares computed read/write footprints. It only reduces when actions are independent and do not affect declared invariants or terminal visibility. Agent program counters only advance, so the state graph is acyclic and satisfies the cycle proviso. Any uncertain footprint, visible transition, or failed proviso expands the full enabled set. This intentionally conservative rule can reduce less than general dynamic partial-order reduction.

The verdict is `SAFE`, `COUNTEREXAMPLE`, or `UNKNOWN`. Hitting a state bound before exhausting the frontier yields `UNKNOWN`, including when a counterexample has also been found, because the bounded verdict is incomplete. Witnesses list the atomic transitions and states needed by the executable replayer.

Verification commands:

```console
python -m compileall -q architecture_backend/interleaving_explorer
python -m architecture_backend.interleaving_explorer.verify --seed 233 --models 1000
python -m architecture_backend.interleaving_explorer.compare --fixtures all --max-states 100000 --replay-counterexamples
```
