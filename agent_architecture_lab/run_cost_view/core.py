"""Workflow run model-usage and cost summaries.

The functions in this module operate on persisted run dictionaries.  They keep
provider usage when a model returns it and fall back to a deterministic local
estimate when the provider omits usage or the run uses the offline prompt path.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Any

from shared_sdk.openai_stdlib import estimate_tokens

# USD per one million tokens.  These are the models offered by the canvas UI.
# Values are intentionally kept in one small table so callers can explain the
# estimate shown to a user and update prices without touching run records.
MODEL_PRICING_USD_PER_MILLION: dict[str, dict[str, float]] = {
    "gpt-4.1-nano": {"input": 0.10, "output": 0.40},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4.1-mini": {"input": 0.40, "output": 1.60},
    "gpt-4.1": {"input": 2.00, "output": 8.00},
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "o4-mini": {"input": 1.10, "output": 4.40},
    "o3-mini": {"input": 1.10, "output": 4.40},
    "o3": {"input": 2.00, "output": 8.00},
    "o1-mini": {"input": 1.10, "output": 4.40},
    "o1": {"input": 15.00, "output": 60.00},
    "gpt-4-turbo": {"input": 10.00, "output": 30.00},
    "gpt-3.5-turbo": {"input": 0.50, "output": 1.50},
}


def _number(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(0, value)


def _money(value: Decimal | float | int) -> float:
    """Round money to eight decimal places while retaining JSON compatibility."""
    rounded = Decimal(str(value)).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
    return float(rounded)


def model_pricing(model: str | None) -> dict[str, float] | None:
    """Return catalog pricing for a model, or ``None`` when it is unpriced."""
    if not isinstance(model, str):
        return None
    model = model.strip()
    pricing = MODEL_PRICING_USD_PER_MILLION.get(model)
    if pricing is not None:
        return pricing
    for family, rates in MODEL_PRICING_USD_PER_MILLION.items():
        if re.fullmatch(re.escape(family) + r"-\d{4}-\d{2}-\d{2}", model):
            return rates
    return None


def estimate_usage(prompt: Any, output: Any, *, source: str = "estimate") -> dict[str, Any]:
    """Create a normalized usage record from text available to the runner."""
    prompt_text = prompt if isinstance(prompt, str) else str(prompt)
    output_text = output if isinstance(output, str) else str(output)
    input_tokens = estimate_tokens(prompt_text)
    output_tokens = estimate_tokens(output_text)
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "source": source,
    }


def normalize_usage(usage: Any, *, source: str = "provider") -> dict[str, Any] | None:
    """Normalize provider or legacy usage payloads to the persisted shape."""
    if isinstance(usage, Mapping):
        input_tokens = usage.get("input_tokens", usage.get("prompt_tokens"))
        output_tokens = usage.get("output_tokens", usage.get("completion_tokens"))
        total_tokens = usage.get("total_tokens")
        source = usage.get("source", source)
    else:
        # TokenUsage is a frozen dataclass in shared_sdk and is intentionally
        # accepted without importing a second representation here.
        input_tokens = getattr(usage, "input_tokens", None)
        output_tokens = getattr(usage, "output_tokens", None)
        total_tokens = getattr(usage, "total_tokens", None)
    if input_tokens is None or output_tokens is None:
        return None
    input_tokens = _number(input_tokens)
    output_tokens = _number(output_tokens)
    total_tokens = _number(total_tokens, input_tokens + output_tokens)
    if total_tokens < input_tokens + output_tokens:
        total_tokens = input_tokens + output_tokens
    if source == "api":
        source = "provider"
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "source": source if isinstance(source, str) and source else "provider",
    }


def cost_for_usage(model: str | None, usage: Any) -> dict[str, Any]:
    """Calculate a cost row for normalized or provider usage."""
    normalized = normalize_usage(usage)
    if normalized is None:
        normalized = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "source": "none"}
    pricing = model_pricing(model)
    if pricing is None:
        cost = 0.0
        price_source = "unpriced"
    else:
        cost = _money(
            Decimal(normalized["input_tokens"]) * Decimal(str(pricing["input"])) / Decimal(1_000_000)
            + Decimal(normalized["output_tokens"]) * Decimal(str(pricing["output"])) / Decimal(1_000_000)
        )
        price_source = "catalog"
    return {
        **normalized,
        "model": model,
        "estimated_cost_usd": cost,
        "price_source": price_source,
    }


def usage_for_prompt(model: str | None, prompt: str, output: str, provider_usage: Any = None) -> dict[str, Any]:
    """Build the usage payload attached to a prompt event."""
    usage = normalize_usage(provider_usage, source="provider") if provider_usage is not None else None
    if usage is None:
        usage = estimate_usage(prompt, output)
    return cost_for_usage(model, usage)


def _step_events(run: dict[str, Any]) -> list[dict[str, Any]]:
    """Group step events while retaining completed calls and the latest status."""
    selected: dict[str, dict[str, Any]] = {}
    events = run.get("events", []) if isinstance(run, dict) else []
    if not isinstance(events, list):
        events = []
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("step"), str):
            continue
        step = event["step"]
        group = selected.setdefault(step, {
            "step": step,
            "latest": event,
            "calls": [],
            "reused_calls": [],
            "execution_index": len(selected),
        })
        if event.get("status") != "running":
            group["latest"] = event
        elif group["latest"].get("status") == "running":
            group["latest"] = event

        if event.get("status") == "complete":
            usage = event.get("usage", event.get("model_usage"))
            if event.get("reused"):
                group["reused_calls"].append(event)
            elif normalize_usage(usage) is not None:
                group["calls"].append(event)
    outputs = run.get("outputs", {}) if isinstance(run, dict) else {}
    if not isinstance(outputs, Mapping):
        outputs = {}
    for step, output in outputs.items():
        if isinstance(step, str) and step not in selected:
            event = {"step": step, "status": "complete", "output": output}
            selected[step] = {
                "step": step,
                "latest": event,
                "calls": [],
                "reused_calls": [],
                "execution_index": len(selected),
            }
    return list(selected.values())


def summarize_run_cost(run: dict[str, Any], *, sort_by: str = "execution", descending: bool = False) -> dict[str, Any]:
    """Return step rows and totals for a persisted workflow run.

    ``sort_by`` accepts ``execution`` (default), ``step``, ``cost`` or
    ``tokens``.  Rows retain the usage source and price source so the detail
    page can explain whether a number came from the provider or a local
    estimate.
    """
    rows: list[dict[str, Any]] = []
    for group in _step_events(run):
        event = group["latest"]
        calls = group["calls"]
        reused = not calls and bool(group["reused_calls"])
        usage_rows = [cost_for_usage(call.get("model"), call.get("usage", call.get("model_usage")))
                      for call in calls]
        display_calls = calls or group["reused_calls"]
        models = list(dict.fromkeys(
            call.get("model") for call in display_calls if isinstance(call.get("model"), str)
        ))
        sources = list(dict.fromkeys(row["source"] for row in usage_rows))
        model = "、".join(models) if models else event.get("model")
        total_input = sum(row["input_tokens"] for row in usage_rows)
        total_output = sum(row["output_tokens"] for row in usage_rows)
        total_tokens = sum(row["total_tokens"] for row in usage_rows)
        total_cost = _money(sum(
            Decimal(str(row["estimated_cost_usd"])) for row in usage_rows
        ))
        price_sources = {row["price_source"] for row in usage_rows}
        if reused:
            usage_source = "reused"
            price_source = "reused"
        elif not usage_rows:
            usage_source = "none"
            if model is None:
                price_source = "none"
            else:
                price_source = "catalog" if model_pricing(model) is not None else "unpriced"
        else:
            usage_source = sources[0] if len(sources) == 1 else "mixed"
            if price_sources == {"catalog"}:
                price_source = "catalog"
            elif "catalog" in price_sources:
                price_source = "partial"
            else:
                price_source = "unpriced"
        row = {
            "step": event["step"],
            "type": event.get("type"),
            "status": event.get("status"),
            "model": model,
            "input_tokens": total_input,
            "output_tokens": total_output,
            "total_tokens": total_tokens,
            "estimated_cost_usd": total_cost,
            "usage_source": usage_source,
            "price_source": price_source,
            "call_count": len(calls),
            "reused": reused,
            "explanation": _explanation({
                "type": event.get("type"),
                "model": model,
                "source": usage_source,
                "price_source": price_source,
                "models": models,
                "sources": sources,
                "call_count": len(calls),
                "reused": reused,
            }),
            "execution_index": group["execution_index"],
        }
        rows.append(row)

    key_map = {
        "step": lambda row: row["step"],
        "cost": lambda row: row["estimated_cost_usd"],
        "tokens": lambda row: row["total_tokens"],
        "execution": lambda row: row["execution_index"],
    }
    if sort_by not in key_map:
        raise ValueError("sort_by must be execution, step, cost or tokens")
    rows.sort(key=key_map[sort_by], reverse=descending)
    total_tokens = sum(row["total_tokens"] for row in rows)
    total_cost = _money(sum(Decimal(str(row["estimated_cost_usd"])) for row in rows))
    return {
        "rows": rows,
        "total_input_tokens": sum(row["input_tokens"] for row in rows),
        "total_output_tokens": sum(row["output_tokens"] for row in rows),
        "total_tokens": total_tokens,
        "total_cost_usd": total_cost,
        "currency": "USD",
        "sort_by": sort_by,
        "descending": bool(descending),
    }


def _explanation(row: dict[str, Any]) -> str:
    if row.get("reused"):
        return "沿用上次结果，本次运行不重复计入用量与费用"
    if row["source"] == "provider":
        source = "服务商返回"
    elif row["source"] in {"estimate", "local", "local_estimate"}:
        source = "本地文本估算"
    elif row["source"] == "none":
        if row.get("type") == "prompt":
            return "提示词步骤没有可用的用量记录，无法估算费用"
        return "该步骤未调用模型"
    elif row["source"] == "mixed":
        source_names = {
            "provider": "服务商返回",
            "estimate": "本地文本估算",
            "local": "本地文本估算",
            "local_estimate": "本地文本估算",
        }
        source = "与".join(dict.fromkeys(
            source_names.get(value, f"用量来源：{value}") for value in row.get("sources", [])
        ))
    else:
        source = f"用量来源：{row['source']}"
    calls = row.get("call_count", 0)
    count = f"，累计 {calls} 次调用" if calls > 1 else ""
    if row["price_source"] == "catalog":
        model = "、".join(row.get("models", [])) or row["model"]
        return f"{source}{count}，按 {model} 公开单价估算"
    if row["price_source"] == "partial":
        return f"{source}{count}，部分模型未找到单价"
    model = "、".join(row.get("models", [])) or row["model"]
    if model:
        return f"{source}{count}，未找到 {model} 的单价"
    return f"{source}{count}，已采集用量，但运行记录中缺少模型名称，无法估算费用"


__all__ = [
    "MODEL_PRICING_USD_PER_MILLION",
    "cost_for_usage",
    "estimate_usage",
    "model_pricing",
    "normalize_usage",
    "summarize_run_cost",
    "usage_for_prompt",
]
