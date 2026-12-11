"""将工作流运行记录序列化为 Markdown 和 CSV。"""

import csv
import io
import json
import re
from datetime import datetime, timezone
from html import escape


_STATUS_LABELS = {
    "queued": "排队中",
    "running": "运行中",
    "pending_approval": "待人工确认",
    "pending_human_edit": "待人工编辑",
    "complete": "已完成",
    "rejected": "已拒绝",
    "error": "失败",
    "skipped": "未执行",
}

_TYPE_LABELS = {
    "prompt": "提示词",
    "tool": "工具调用",
    "router": "路由判断",
    "condition": "条件判断",
    "reviewer": "结果检查",
    "approval": "人工确认",
    "human_edit": "人工编辑",
    "file_write": "文件写入",
    "output": "输出",
    "list_iteration": "列表循环",
}


def _value_text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _time_text(value):
    if not isinstance(value, str) or not value:
        return ""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if parsed.tzinfo is None:
        return parsed.isoformat(sep=" ")
    parsed = parsed.astimezone(timezone.utc)
    result = parsed.strftime("%Y-%m-%d %H:%M:%S")
    if parsed.microsecond:
        result += f".{parsed.microsecond // 1000:03d}"
    return f"{result} UTC"


def _workflow_nodes(record):
    workflow = record.get("workflowDefinition") or record.get("workflow")
    if not isinstance(workflow, dict):
        return {}

    nodes = {}

    def add(items):
        for node in items:
            if not isinstance(node, dict):
                continue
            identifier = node.get("id")
            if isinstance(identifier, str):
                nodes[identifier] = node
            subflow = node.get("subflow")
            if isinstance(subflow, dict):
                add(subflow.get("nodes", []))

    add(workflow.get("nodes", []))
    return nodes


def _step_events(record):
    steps = {}
    for event in record.get("events", []):
        if (not isinstance(event, dict) or not isinstance(event.get("step"), str)
                or event.get("type") == "list_iteration_item"):
            continue
        identifier = event["step"]
        if identifier not in steps:
            steps[identifier] = {"first": event, "latest": event}
        else:
            steps[identifier]["latest"] = event
    return steps


def _run_values(record):
    events = record.get("events", [])
    starts = [event.get("started_at") for event in events
              if isinstance(event, dict) and event.get("started_at")]
    ends = [event.get("ended_at") for event in events
            if isinstance(event, dict) and event.get("ended_at")]
    start = starts[0] if starts else record.get("createdAt")
    end = ends[-1] if ends else ""
    if not end and record.get("status") in {"complete", "error", "rejected"}:
        end = record.get("updatedAt", "")

    workflow = record.get("workflowDefinition") or record.get("workflow")
    if isinstance(workflow, dict):
        workflow_name = record.get("workflow_name") or workflow.get("name") or "未命名工作流"
    else:
        workflow_name = record.get("workflow_name") or workflow or "未命名工作流"
    return workflow_name, start, end


def _step_rows(record):
    nodes = _workflow_nodes(record)
    rows = []
    for identifier, grouped in _step_events(record).items():
        first, event = grouped["first"], grouped["latest"]
        node = nodes.get(identifier, {})
        label = node.get("label") or identifier
        kind = event.get("type") or node.get("type")
        status = event.get("status") or "unknown"
        rows.append({
            "name": str(label),
            "id": identifier,
            "type": _TYPE_LABELS.get(kind, kind or "步骤"),
            "status": _STATUS_LABELS.get(status, status if status != "unknown" else "未知"),
            "started_at": _time_text(event.get("started_at") or first.get("started_at")),
            "ended_at": _time_text(event.get("ended_at")),
            "duration_ms": event.get("duration_ms"),
            "output": _value_text(event.get("output")),
            "error": _value_text(event.get("error")),
        })
    return rows


def _markdown_escape(value):
    text = str(value).replace("\r", " ").replace("\n", " ")
    text = escape(text, quote=False)
    for character in "\\`*_[]|":
        text = text.replace(character, f"\\{character}")
    return text


def _fence(value):
    longest = max((len(run) for run in re.findall(r"`+", value)), default=0)
    return "`" * max(3, longest + 1)


def _block(value):
    if not value:
        return "无输出"
    fence = _fence(value)
    return f"{fence}\n{value}\n{fence}"


def export_markdown(record):
    """将一个运行记录序列化为结构化 Markdown 摘要。"""
    steps = _step_rows(record)
    workflow_name, started_at, ended_at = _run_values(record)
    lines = [
        "# 工作流运行记录",
        "",
        f"- 工作流：{_markdown_escape(workflow_name)}",
        f"- 运行编号：{_markdown_escape(record.get('id', ''))}",
        f"- 流程状态：{_markdown_escape(_STATUS_LABELS.get(record.get('status'), record.get('status') or '未知'))}",
        f"- 开始时间：{_markdown_escape(_time_text(started_at) or '—')}",
        f"- 结束时间：{_markdown_escape(_time_text(ended_at) or '—')}",
        "",
        "## 步骤结果",
    ]
    if not steps:
        lines.extend(["", "暂无步骤记录。"])
    for step in steps:
        lines.extend([
            "",
            f"### {_markdown_escape(step['name'])}（{_markdown_escape(step['id'])}）",
            "",
            f"- 类型：{_markdown_escape(step['type'])}",
            f"- 状态：{_markdown_escape(step['status'])}",
            f"- 开始时间：{_markdown_escape(step['started_at'] or '—')}",
            f"- 结束时间：{_markdown_escape(step['ended_at'] or '—')}",
            f"- 耗时：{step['duration_ms'] if step['duration_ms'] is not None else '—'} 毫秒",
            "",
            "输出：",
            "",
            _block(step["output"]),
        ])
        if step["error"]:
            lines.extend(["", "错误信息：", "", _block(step["error"])])
    if record.get("error"):
        lines.extend(["", "## 流程错误", "", _block(_value_text(record["error"]))])
    return "\n".join(lines) + "\n"


def export_csv(record):
    """将一个运行记录中的步骤清单序列化为 UTF-8 CSV 文本。"""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["步骤名称", "步骤编号", "步骤类型", "步骤状态", "开始时间", "结束时间",
                     "耗时（毫秒）", "步骤输出", "错误信息"])
    for step in _step_rows(record):
        writer.writerow([step["name"], step["id"], step["type"], step["status"],
                         step["started_at"], step["ended_at"],
                         "" if step["duration_ms"] is None else step["duration_ms"],
                         step["output"], step["error"]])
    return stream.getvalue()


__all__ = ["export_markdown", "export_csv"]
