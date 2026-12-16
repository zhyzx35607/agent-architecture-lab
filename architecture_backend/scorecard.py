"""Generate architecture run scorecards and Markdown exports."""

from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from architecture_backend.run_trends import summarize_architecture_trends

_DEFAULT_TARGETS = {"completion_rate": 1.0, "correctness_rate": 1.0}
_CRITERIA = {
    "completion_rate": {
        "label": "完成率",
        "field": "completion_status",
        "passing_value": "已完成",
    },
    "correctness_rate": {
        "label": "产物正确率",
        "field": "output_correctness",
        "passing_value": "正确",
    },
}
_METRIC_LABELS = {
    "tool_calls": "文件操作调用",
    "execution_steps": "执行步骤",
    "event_count": "事件数",
    "elapsed_ms": "实测耗时（毫秒）",
    "model_calls": "模型调用",
}


def _validated_targets(targets: Mapping[str, float] | None) -> dict[str, float]:
    configured = dict(_DEFAULT_TARGETS)
    if targets is None:
        return configured
    if not isinstance(targets, Mapping):
        raise TypeError("targets must be a mapping")

    unknown = set(targets) - set(_CRITERIA)
    if unknown:
        raise ValueError(f"Unknown scorecard targets: {', '.join(sorted(unknown))}")
    for key, value in targets.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
            or value > 1
        ):
            raise ValueError(f"Target for {key!r} must be a finite rate between 0 and 1")
        configured[key] = float(value)
    return configured


def _criterion(
    runs: list[dict[str, Any]],
    key: str,
    target: float,
    actual: float | None,
) -> dict[str, Any]:
    definition = _CRITERIA[key]
    recorded_runs = sum(
        isinstance(run.get(definition["field"]), str)
        and bool(run[definition["field"]].strip())
        for run in runs
    )
    met_runs = sum(
        run.get(definition["field"]) == definition["passing_value"]
        for run in runs
    )
    return {
        "label": definition["label"],
        "actual": actual,
        "target": target,
        "met": None if actual is None else actual >= target,
        "met_runs": met_runs,
        "recorded_runs": recorded_runs,
        "total_runs": len(runs),
    }


def generate_architecture_scorecard(
    history_root: str | Path,
    architecture_id: str,
    *,
    targets: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Build a scorecard for one architecture across its recorded history.

    Completion and correctness rates use every recorded run as the denominator.
    Missing statuses therefore do not increase a rate. With no runs, criterion
    rates and the overall ``met`` value are ``None``. Metric aggregates are
    included for reference and do not participate in the gate.
    """
    configured_targets = _validated_targets(targets)
    summary = summarize_architecture_trends(history_root, architecture_id)
    architecture = summary["architectures"][0]
    runs = architecture["runs"]
    actual_rates = {
        "completion_rate": architecture["completion_rate"],
        "correctness_rate": architecture["correctness_rate"],
    }
    criteria = {
        key: _criterion(runs, key, configured_targets[key], actual_rates[key])
        for key in _CRITERIA
    }
    met_values = [criterion["met"] for criterion in criteria.values()]
    overall_met = None if not runs else all(met_values)
    metrics = architecture["metrics"]
    reference_metrics = {
        metric: {
            "label": label,
            "target": "仅供参考",
            "status": "不参与判定",
            "summary": metrics[metric],
        }
        for metric, label in _METRIC_LABELS.items()
    }

    return {
        "history_root": summary["history_root"],
        "history_file_count": summary["history_file_count"],
        "architecture_id": architecture["architecture_id"],
        "display_name": architecture["display_name"],
        "run_count": architecture["run_count"],
        "met": overall_met,
        "targets": configured_targets,
        "criteria": criteria,
        "unmet_criteria": [
            key for key, criterion in criteria.items() if criterion["met"] is False
        ],
        "metrics": metrics,
        "reference_metrics": reference_metrics,
        "runs": runs,
    }


def _markdown_cell(value: Any) -> str:
    if value is None:
        return "—"
    return str(value).replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>")


def _format_number(value: Any, metric: str | None = None) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _markdown_cell(value)
    if not math.isfinite(value):
        return "—"
    if metric == "elapsed_ms":
        return f"{value:.3f}"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _format_rate(value: Any) -> str:
    if value is None:
        return "无数据"
    return f"{value * 100:.1f}%"


def _criterion_status(value: Any) -> str:
    if value is None:
        return "无数据"
    return "达标" if value else "未达标"


def export_architecture_scorecard_markdown(scorecard: Mapping[str, Any]) -> str:
    """Render a generated scorecard as a standalone Markdown report."""
    if not isinstance(scorecard, Mapping):
        raise TypeError("scorecard must be a mapping")

    architecture_id = scorecard.get("architecture_id", "未知架构")
    display_name = scorecard.get("display_name") or architecture_id
    criteria = scorecard.get("criteria")
    reference_metrics = scorecard.get("reference_metrics")
    criteria = criteria if isinstance(criteria, Mapping) else {}
    reference_metrics = reference_metrics if isinstance(reference_metrics, Mapping) else {}

    overall_met = scorecard.get("met")
    overall_label = _criterion_status(overall_met)
    unmet_criteria = scorecard.get("unmet_criteria")
    if isinstance(unmet_criteria, list) and unmet_criteria:
        unmet_labels = [
            criteria[key].get("label", key)
            for key in unmet_criteria
            if key in criteria and isinstance(criteria[key], Mapping)
        ]
        unmet_text = "、".join(_markdown_cell(label) for label in unmet_labels) or "无"
    elif overall_met is None:
        unmet_text = "无数据"
    else:
        unmet_text = "无"

    lines = [
        "# 架构运行评分卡",
        "",
        f"- 架构：{_markdown_cell(display_name)}（`{_markdown_cell(architecture_id)}`）",
        f"- 历史记录数：{_format_number(scorecard.get('run_count'))}",
        f"- 判定：{overall_label}",
        f"- 未达标项：{unmet_text}",
        "",
        "## 目标检查",
        "",
        "| 评估项 | 实际值 | 目标值 | 达标状态 | 达标记录 / 总记录 |",
        "| --- | ---: | ---: | --- | ---: |",
    ]
    for key in _CRITERIA:
        criterion = criteria.get(key)
        if not isinstance(criterion, Mapping):
            continue
        met_runs = _format_number(criterion.get("met_runs"))
        total_runs = _format_number(criterion.get("total_runs"))
        lines.append(
            f"| {_markdown_cell(criterion.get('label', key))} | "
            f"{_format_rate(criterion.get('actual'))} | "
            f"{_format_rate(criterion.get('target'))} | "
            f"{_criterion_status(criterion.get('met'))} | {met_runs} / {total_runs} |"
        )

    lines.extend([
        "",
        "目标率以全部历史运行记录为分母，缺失状态按未达标计入。无运行记录时实际值与判定为无数据。",
        "",
        "## 参考指标",
        "",
        "| 指标 | 有效记录 | 平均值 | 最小值 | 最大值 | 目标 | 判定 |",
        "| --- | ---: | ---: | ---: | ---: | --- | --- |",
    ])
    for metric, label in _METRIC_LABELS.items():
        details = reference_metrics.get(metric)
        if not isinstance(details, Mapping):
            details = {}
        metric_summary = details.get("summary")
        if not isinstance(metric_summary, Mapping):
            metric_summary = {}
        lines.append(
            f"| {_markdown_cell(details.get('label', label))} | "
            f"{_format_number(metric_summary.get('count'))} | "
            f"{_format_number(metric_summary.get('average'), metric)} | "
            f"{_format_number(metric_summary.get('min'), metric)} | "
            f"{_format_number(metric_summary.get('max'), metric)} | "
            f"{_markdown_cell(details.get('target', '仅供参考'))} | "
            f"{_markdown_cell(details.get('status', '不参与判定'))} |"
        )

    return "\n".join(lines) + "\n"
