"""JSON command line interface for the constraint planner."""

import argparse
import json
import sys
from pathlib import Path

from .engine import Action, Atom, Budget, Goal, Plan, Planner, PlanningError, State, replan, verify_plan


def parse_atom(data: dict[str, object]) -> Atom:
    if set(data) - {"predicate", "value"} or "predicate" not in data:
        raise ValueError("atom requires predicate and optionally value")
    return Atom(str(data["predicate"]), data.get("value", True))  # type: ignore[arg-type]


def parse_state(data: dict[str, object]) -> State:
    return State.create((parse_atom(item) for item in data.get("facts", [])),
                        data.get("resources", {}))  # type: ignore[arg-type]


def parse_goal(data: dict[str, object]) -> Goal:
    return Goal(frozenset(parse_atom(item) for item in data.get("all", [])),
                tuple(frozenset(parse_atom(item) for item in group)
                      for group in data.get("any", [])))  # type: ignore[arg-type]


def parse_input(data: dict[str, object]) -> tuple[State, Goal, Planner, dict[str, object] | None]:
    actions = [Action.create(
        name=item["name"], preconditions=(parse_atom(atom) for atom in item.get("preconditions", [])),
        add_effects=(parse_atom(atom) for atom in item.get("add", [])),
        delete_effects=(parse_atom(atom) for atom in item.get("delete", [])), costs=item.get("costs", {}),
        tokens=item.get("tokens", 0), tool_calls=item.get("tool_calls", 0), latency=item.get("latency", 0),
    ) for item in data.get("actions", [])]  # type: ignore[union-attr,arg-type]
    budget_data = data.get("budget", {})
    budget = Budget(**budget_data)  # type: ignore[arg-type]
    planner = Planner(actions, int(data.get("max_expansions", 10_000)),
                      (lambda action: sum(amount for resource, amount in action.costs
                                          if resource == data["cost_by_resource"]))
                      if data.get("cost_by_resource") else None, budget=budget)
    previous = data.get("previous_plan")
    return parse_state(data.get("initial", {})), parse_goal(data.get("goal", {})), planner, previous  # type: ignore[arg-type,return-value]


def plan_to_json(plan: Plan) -> dict[str, object]:
    return {"plan": [action.name for action in plan.actions], "estimated_cost": plan.cost,
            "expanded": plan.expanded, "budget_consumption": plan.consumption.to_dict(),
            "final_state": {"facts": [{"predicate": atom.predicate, "value": atom.value}
                                        for atom in sorted(plan.final_state.facts)],
                            "resources": plan.final_state.resource_map()}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=Path, help="JSON request file, or stdin when omitted")
    args = parser.parse_args(argv)
    try:
        raw = args.input.read_text(encoding="utf-8") if args.input else sys.stdin.read()
        request = json.loads(raw)
        initial, goal, planner, previous_data = parse_input(request)
        if previous_data:
            by_name = {action.name: action for action in planner.actions}
            prior_actions = tuple(by_name[name] for name in previous_data["actions"])
            state = initial
            for action in prior_actions:
                if action.applicable(state):
                    state = action.apply(state)
            previous = Plan(prior_actions, state,
                            sum(planner.cost_function(action) for action in prior_actions), 0)
            completed = int(previous_data.get("completed", 0))
            plan = replan(planner, initial, goal, previous, completed,
                          (parse_atom(item) for item in request.get("observations", [])))
        else:
            plan = planner.plan(initial, goal)
        replay = verify_plan(initial, goal, plan.actions)
        if not replay["valid"]:
            raise PlanningError({"code": "internal_verification_failed", **replay})
        print(json.dumps({"ok": True, **plan_to_json(plan)}, sort_keys=True))
        return 0
    except PlanningError as error:
        print(json.dumps({"ok": False, "diagnostics": error.diagnostics}, sort_keys=True))
        return 2
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
        print(json.dumps({"ok": False, "diagnostics": {"code": "invalid_input", "message": str(error)}}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
