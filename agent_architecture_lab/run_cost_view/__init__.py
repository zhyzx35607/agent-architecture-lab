"""Summaries for model token usage and estimated workflow costs."""

from math import isfinite


def summarize_run_cost(events):
    """Aggregate model usage from completed workflow step events."""
    steps = []
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict) or event.get("status") != "complete":
            continue
        usage = event.get("model_usage")
        if not isinstance(usage, dict):
            continue
        step = event.get("step")
        if not isinstance(step, str) or not step:
            continue

        row = {"step": step}
        for field in (
            "model", "input_tokens", "output_tokens", "total_tokens", "source", "execution",
            "currency", "estimated_cost_usd", "input_usd_per_million_tokens",
            "output_usd_per_million_tokens", "pricing_source",
        ):
            if field in usage:
                row[field] = usage[field]
        steps.append(row)

    totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    priced_cost = 0.0
    unpriced_steps = []
    for row in steps:
        for field in totals:
            count = row.get(field)
            if type(count) is int and count >= 0:
                totals[field] += count
        cost = row.get("estimated_cost_usd")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool) and isfinite(cost) and cost >= 0:
            priced_cost += cost
        else:
            unpriced_steps.append(row["step"])

    totals.update({
        "currency": "USD",
        "estimated_cost_usd": round(priced_cost, 10) if not unpriced_steps else None,
    })
    result = {"steps": steps, "totals": totals}
    if unpriced_steps:
        result["unpriced_steps"] = unpriced_steps
    return result


__all__ = ["summarize_run_cost"]
