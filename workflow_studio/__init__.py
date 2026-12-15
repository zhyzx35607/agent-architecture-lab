"""A small local editor and runner for file-to-briefing workflows."""

import ipaddress
import json
import os
import re
import threading
import uuid
from copy import deepcopy
from csv import DictWriter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html import escape
from io import StringIO
from pathlib import Path
from time import perf_counter
from urllib.parse import parse_qs, quote, unquote, urlsplit

import yaml

from agent_architecture_lab.human_approval import HumanApprovalRunStore
from agent_architecture_lab.run_cost_view import summarize_run_cost
from agent_architecture_lab.run_export import export_csv, export_markdown
from agent_architecture_lab.run_cost_view import summarize_run_cost
from agent_architecture_lab.published_workflows.store import (
    PublishedWorkflowStore,
    openapi_document,
)
from agent_architecture_lab.workflow_canvas import (
    dump_workflow as dump_canvas_workflow,
)
from agent_architecture_lab.workflow_canvas import (
    load_workflow as load_canvas_workflow,
)
from agent_architecture_lab.workflow_canvas import (
    run_workflow as run_canvas_workflow,
)
from agent_architecture_lab.workflow_canvas import (
    validate_workflow as validate_canvas_workflow,
)
from agent_architecture_lab.workflow_canvas.engine import (
    ApprovalRequired,
    HumanEditRequired,
)
from agent_architecture_lab.workflow_retry import prepare_step_retry_checkpoint
from agent_architecture_lab.workflow_canvas.store import CanvasWorkflowStore
from agent_architecture_lab.workflow_share import (
    copy_for_import as copy_canvas_for_import,
    inspect as inspect_canvas_import,
)
from agent_architecture_lab.workflow_compare import ComparisonStore
from agent_architecture_lab.workflow_gallery import (
    list_workflows as list_gallery_workflows,
)
from agent_architecture_lab.workflow_starters import (
    list_workflows as list_workflow_starters,
)
from agent_architecture_lab.workflow_templates import WorkflowTemplateStore
from agent_architecture_lab.workflow_forms import WorkflowFormStore, map_inputs as map_form_inputs
from agent_architecture_lab.workflow_favorites import WorkflowFavoritesStore
from architecture_backend.comparison import (
    compare_architectures,
    get_architecture,
    list_architectures,
)
from architecture_backend.decisions import ArchitectureDecisionStore
from shared_sdk.openai_stdlib import OpenAIClient

_HTML = Path(__file__).with_name("index.html")
_CANVAS_HTML = Path(__file__).parents[1] / "agent_architecture_lab" / "workflow_canvas" / "index.html"
_COMPARE_HTML = Path(__file__).parents[1] / "agent_architecture_lab" / "workflow_compare" / "index.html"
_RUN_COMPARE_HTML = Path(__file__).parents[1] / "agent_architecture_lab" / "run_compare" / "index.html"
_ARCHITECTURE_COMPARE_HTML = Path(__file__).with_name("architecture_compare.html")
_ARCHITECTURE_SAMPLE_RUN = (
    Path(__file__).parents[1] / "examples" / "architecture_comparison" / "sample-run" / "comparison.json"
)
_DECISIONS_HTML = Path(__file__).with_name("architecture_decisions.html")
_DECISION_SHARE_HTML = Path(__file__).with_name("architecture_decision_share.html")
_FORM_HTML = Path(__file__).parents[1] / "agent_architecture_lab" / "workflow_forms" / "index.html"
_FORM_EDITOR_JS = Path(__file__).parents[1] / "agent_architecture_lab" / "workflow_forms" / "editor.js"
_RUN_COST_VIEW_JS = Path(__file__).parents[1] / "agent_architecture_lab" / "run_cost_view" / "view.js"
_WORKFLOW_DIR = "workflows"
_STEP_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_TEMPLATE = re.compile(r"\{\{\s*((?:input\.)?[A-Za-z][A-Za-z0-9_-]*)\s*\}\}")
_WORKFLOW_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_RUN_ID = re.compile(r"^[a-f0-9]{32}$")
_TEXT_SUFFIXES = {"", ".cfg", ".csv", ".ini", ".json", ".md", ".py", ".rst",
                  ".toml", ".txt", ".yaml", ".yml"}
_IGNORED_DIRS = {".git", ".pytest_cache", "__pycache__", "node_modules", "target",
                 ".venv", "venv"}
_CANVAS_FORM_PREFIX = "canvas-"


def _decision_print_text(value):
    if value is None or value == "" or value == []:
        return "暂无资料"
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False, indent=2)
    return escape(str(value))


def _architecture_decision_print_page(decision):
    first = decision["first"]
    second = decision["second"]
    selected = first if decision["selected_id"] == first["id"] else second
    dimensions = []
    for row in decision["dimensions"]:
        dimensions.append(
            "<section class=\"dimension\">"
            f"<h3>{escape(str(row['label']))}</h3>"
            "<div class=\"dimension-values\">"
            f"<section><h4>{escape(str(first['name']))}</h4>"
            f"<p>{_decision_print_text(row['first'])}</p></section>"
            f"<section><h4>{escape(str(second['name']))}</h4>"
            f"<p>{_decision_print_text(row['second'])}</p></section>"
            "</div></section>"
        )
    if not dimensions:
        dimensions.append('<p class="muted">此记录未包含比较维度。</p>')

    record_id = escape(str(decision["id"]), quote=True)
    created_at = escape(str(decision["created_at"]))
    first_label = f"{escape(str(first['name']))}（{escape(str(first['id']))}）"
    second_label = f"{escape(str(second['name']))}（{escape(str(second['id']))}）"
    selected_label = f"{escape(str(selected['name']))}（{escape(str(selected['id']))}）"
    return f"""<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>架构决策记录 - {escape(str(first['name']))} 与 {escape(str(second['name']))}</title>
<style>
:root{{color-scheme:light;--ink:#172521;--muted:#61716b;--line:#d7e1dc;--paper:#fff;--green:#166b54;--mint:#e2f3ec}}
*{{box-sizing:border-box}}body{{margin:0;background:#f3f6f4;color:var(--ink);font:15px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif}}main{{max-width:900px;margin:auto;padding:24px 20px 48px}}h1{{font-size:28px;line-height:1.25;margin:0 0 6px}}h2{{font-size:19px;margin:0 0 14px}}h3{{font-size:16px;margin:0 0 10px}}h4{{font-size:13px;margin:0 0 8px;color:var(--muted)}}.subtitle,.muted{{color:var(--muted);font-size:13px}}.subtitle{{margin:0 0 20px}}.panel{{background:var(--paper);border:1px solid var(--line);border-radius:9px;padding:18px;margin:0 0 14px}}.facts{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:0}}.facts div{{min-width:0}}.facts dt{{font-size:12px;color:var(--muted);margin-bottom:3px}}.facts dd{{margin:0;overflow-wrap:anywhere}}.option-summaries{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:14px 0 0}}.option-summary{{min-width:0;padding:12px;border:1px solid var(--line);border-radius:8px}}.option-summary h3{{margin-bottom:6px}}.option-summary p{{margin:0}}.chosen{{border-left:4px solid var(--green);background:var(--mint);padding:10px 12px;margin:0 0 12px}}.content{{white-space:pre-wrap;overflow-wrap:anywhere;margin:0}}.dimension-list{{display:grid;gap:12px}}.dimension{{border:1px solid var(--line);border-radius:8px;overflow:hidden;break-inside:avoid;page-break-inside:avoid}}.dimension h3{{background:#f5f8f6;padding:10px 12px;margin:0;border-bottom:1px solid var(--line)}}.dimension-values{{display:grid;grid-template-columns:1fr 1fr}}.dimension-values section{{min-width:0;padding:12px}}.dimension-values section+section{{border-left:1px solid var(--line)}}.dimension-values p{{white-space:pre-wrap;overflow-wrap:anywhere;margin:0}}.navigation a{{color:var(--green)}}.navigation{{margin:0 auto;max-width:900px;padding:18px 20px 0}}.actions{{display:flex;gap:10px;margin:0 0 18px}}.actions a,.actions button{{font:inherit;font-size:14px;background:var(--green);color:white;border:1px solid var(--green);border-radius:6px;padding:8px 12px;text-decoration:none;cursor:pointer}}.actions a{{background:#fff;color:var(--green)}}
@media(max-width:600px){{main{{padding:18px 14px 32px}}.facts,.option-summaries,.dimension-values{{grid-template-columns:1fr}}.dimension-values section+section{{border-left:0;border-top:1px solid var(--line)}}}}
@media print{{@page{{margin:16mm}}body{{background:#fff;color:#000;font-size:11pt}}main{{max-width:none;padding:0}}.panel{{border:0;border-bottom:1px solid #bbb;border-radius:0;padding:10px 0;margin-bottom:12px}}nav,.navigation,.actions,.screen-only{{display:none!important}}h1{{font-size:22pt}}h2{{font-size:15pt}}h3{{font-size:12pt}}.option-summaries{{gap:8mm}}.option-summary{{break-inside:avoid;page-break-inside:avoid}}.dimension{{border-color:#aaa}}.dimension h3{{background:#eee}}.dimension-values section+section{{border-color:#bbb}}}}
</style>
<nav class="navigation screen-only" aria-label="页面导航"><a href="/architecture-decisions/{record_id}">← 返回决策详情</a></nav>
<main>
  <div class="actions screen-only"><button type="button" onclick="window.print()">打印或另存为 PDF</button><a href="/architecture-decisions/{record_id}">返回决策详情</a></div>
  <h1>架构决策记录</h1>
  <p class="subtitle">方案比较与决策依据 · 记录时间：{created_at}</p>
  <section class="panel" aria-labelledby="decision-heading">
    <h2 id="decision-heading">决策结论</h2>
    <p class="chosen">选定方案：{selected_label}</p>
    <dl class="facts"><div><dt>方案一</dt><dd>{first_label}</dd></div><div><dt>方案二</dt><dd>{second_label}</dd></div></dl>
    <div class="option-summaries"><section class="option-summary"><h3>{escape(str(first['name']))}：方案简介</h3><p class="content">{_decision_print_text(first.get('summary'))}</p></section><section class="option-summary"><h3>{escape(str(second['name']))}：方案简介</h3><p class="content">{_decision_print_text(second.get('summary'))}</p></section></div>
    <h3>结论说明</h3><p class="content">{_decision_print_text(decision['conclusion'])}</p>
  </section>
  <section class="panel" aria-labelledby="rationale-heading">
    <h2 id="rationale-heading">补充理由</h2>
    <p class="content">{_decision_print_text(decision['rationale'])}</p>
  </section>
  <section class="panel" aria-labelledby="dimensions-heading">
    <h2 id="dimensions-heading">比较维度</h2>
    <div class="dimension-list">{''.join(dimensions)}</div>
  </section>
</main>
</html>"""


def _architecture_decision_markdown_page(identifier, markdown):
    record_id = escape(str(identifier), quote=True)
    escaped_markdown = escape(str(markdown))
    return f"""<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>架构决策 Markdown 预览</title>
<style>
:root{{color-scheme:light;--ink:#172521;--muted:#61716b;--line:#d7e1dc;--paper:#fff;--green:#166b54}}
*{{box-sizing:border-box}}body{{margin:0;background:#f3f6f4;color:var(--ink);font:15px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif}}main{{max-width:1000px;margin:auto;padding:24px 20px 48px}}h1{{font-size:28px;line-height:1.25;margin:0 0 6px}}.subtitle{{color:var(--muted);font-size:13px;margin:0 0 20px}}.actions{{display:flex;flex-wrap:wrap;gap:10px;margin:0 0 18px}}.actions a{{font:inherit;font-size:14px;background:var(--green);color:#fff;border:1px solid var(--green);border-radius:6px;padding:8px 12px;text-decoration:none;cursor:pointer}}.actions a.secondary{{background:#fff;color:var(--green)}}.markdown-preview{{margin:0;background:var(--paper);border:1px solid var(--line);border-radius:9px;padding:18px;white-space:pre-wrap;overflow-wrap:anywhere;tab-size:4}}
@media(max-width:600px){{main{{padding:18px 14px 32px}}}}
</style>
<main>
  <div class="actions"><a class="secondary" href="/architecture-decisions/{record_id}">返回决策详情</a><a href="/api/architecture-decisions/{record_id}/markdown" download="architecture-decision-{record_id}.md">下载 Markdown</a></div>
  <h1>Markdown 预览</h1>
  <p class="subtitle">此页面显示架构决策记录的 Markdown 原文。</p>
  <pre class="markdown-preview">{escaped_markdown}</pre>
</main>
</html>"""


def _canvas_form_inputs(workflow):
    """Find root input names used as list sources in a canvas workflow."""
    node_ids = {node["id"] for node in workflow.get("nodes", [])}
    names = []
    for node in workflow.get("nodes", []):
        if node.get("type") != "list_iteration":
            continue
        source = node.get("items", "")
        if source.startswith("input."):
            source = source.removeprefix("input.")
        if "." not in source and source not in node_ids:
            names.append(source)
    return list(dict.fromkeys(names))


def validate_workflow(workflow):
    """Validate the deliberately small YAML workflow format."""
    if not isinstance(workflow, dict):
        raise TypeError("工作流必须是 YAML 映射")
    if not isinstance(workflow.get("name"), str) or not workflow["name"].strip():
        raise ValueError("工作流需要填写名称")
    if not isinstance(workflow.get("model", "gpt-4o-mini"), str) or not workflow.get("model", "gpt-4o-mini").strip():
        raise ValueError("工作流需要填写模型名称")
    steps = workflow.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("工作流至少需要包含一个步骤")

    seen = set()
    for step in steps:
        if not isinstance(step, dict):
            raise TypeError("每个步骤都必须是 YAML 映射")
        identifier = step.get("id")
        if not isinstance(identifier, str) or not _STEP_ID.fullmatch(identifier):
            raise ValueError("步骤 ID 必须以字母开头，且只能包含字母、数字、下划线或连字符")
        if identifier in seen:
            raise ValueError(f"步骤 ID 重复：{identifier}")
        seen.add(identifier)
        kind = step.get("type")
        if kind == "read_file":
            field = "path"
        elif kind == "prompt_model":
            field = "prompt"
        elif kind == "offline_triage":
            field = "ticket"
        elif kind == "write_markdown":
            field = "path"
            if not isinstance(step.get("content"), str):
                raise ValueError(f"步骤 {identifier} 需要填写 Markdown 内容")
        else:
            raise ValueError(f"步骤 {identifier} 的类型不受支持")
        if not isinstance(step.get(field), str) or not step[field].strip():
            field_name = {"path": "文件路径", "prompt": "提示词", "ticket": "工单内容"}[field]
            raise ValueError(f"步骤 {identifier} 需要填写{field_name}")
    return workflow


def workflow_inputs(workflow):
    """Return declared invocation parameters, or infer input placeholders."""
    validate_workflow(workflow)
    parameters = workflow.get("parameters")
    if isinstance(parameters, dict) and parameters:
        return list(parameters)
    names = []
    for step in workflow["steps"]:
        for value in step.values():
            if isinstance(value, str):
                names.extend(match.removeprefix("input.") for match in _TEMPLATE.findall(value)
                             if match.startswith("input."))
    return list(dict.fromkeys(names))


def load_workflow(path):
    """Load and validate a YAML workflow from a file."""
    with Path(path).open(encoding="utf-8") as stream:
        workflow = yaml.safe_load(stream)
    return validate_workflow(workflow)


def dump_workflow(workflow):
    """Serialize a validated workflow as readable YAML."""
    validate_workflow(workflow)
    return yaml.safe_dump(workflow, sort_keys=False, allow_unicode=True, default_flow_style=False)


def _confined_path(root, value, *, must_exist=False):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请选择文件路径")
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("文件路径必须位于所选项目目录内")
    candidate = root / relative
    resolved = candidate.resolve(strict=must_exist)
    try:
        resolved.relative_to(root)
    except ValueError:
        raise ValueError("文件路径必须位于所选项目目录内") from None
    current = root
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise ValueError("编辑器不支持符号链接")
    return resolved


def _render(template, outputs, input_values=None):
    def replace(match):
        key = match.group(1)
        if key.startswith("input."):
            name = key.removeprefix("input.")
            if input_values is None or name not in input_values:
                raise ValueError(f"步骤引用了不可用的输入：{name}")
            value = input_values[name]
            return "" if value is None else str(value)
        if key not in outputs:
            raise ValueError(f"步骤引用了尚未生成的输出：{key}")
        return outputs[key]

    return _TEMPLATE.sub(replace, template)


def _execute_step(step, workflow, root, outputs, input_values=None, client=None):
    """Execute one real workflow step using the same code path for every runner."""
    identifier = step["id"]
    kind = step["type"]
    if kind == "read_file":
        path = _confined_path(root, _render(step["path"], outputs, input_values), must_exist=True)
        if not path.is_file():
            raise ValueError(f"步骤 {identifier} 必须指向一个文件")
        output = path.read_text(encoding="utf-8")
        event = {"step": identifier, "type": kind, "status": "complete", "output": output}
    elif kind == "prompt_model":
        prompt = _render(step["prompt"], outputs, input_values)
        if client is None:
            client = OpenAIClient(base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
        result = client.chat_completions(
            workflow.get("model", "gpt-4o-mini"), [{"role": "user", "content": prompt}]
        )
        output = result.text
        event = {"step": identifier, "type": kind, "status": "complete", "output": output}
    elif kind == "offline_triage":
        ticket = _render(step["ticket"], outputs, input_values).strip()
        if not ticket:
            raise ValueError("必须填写工单内容")
        text = ticket.casefold()
        if any(word in text for word in ("refund", "invoice", "billing", "payment", "charge")):
            category = "billing"
        elif any(word in text for word in ("login", "sign in", "password", "locked out", "account")):
            category = "account access"
        elif any(word in text for word in ("error", "crash", "broken", "bug", "failed")):
            category = "technical issue"
        else:
            category = "general support"
        priority = "high" if any(word in text for word in (
            "urgent", "outage", "service down", "cannot access", "can't access", "locked out"
        )) else "normal"
        output = json.dumps({"category": category, "priority": priority}, ensure_ascii=False)
        event = {"step": identifier, "type": kind, "status": "complete", "output": output}
    else:
        content = _render(step["content"], outputs, input_values)
        output_path = _render(step["path"], outputs, input_values)
        path = _confined_path(root, output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path = _confined_path(root, output_path)
        path.write_text(content, encoding="utf-8", newline="")
        output = content
        event = {"step": identifier, "type": kind, "status": "complete", "output": output,
                 "file": path.relative_to(root).as_posix()}
    return output, event, client


def _resolved_step_input(step, outputs, input_values):
    """Return the values a step receives after resolving workflow references."""
    fields = {
        "read_file": ("path",),
        "prompt_model": ("prompt",),
        "offline_triage": ("ticket",),
        "write_markdown": ("path", "content"),
    }[step["type"]]
    resolved = {field: _render(step[field], outputs, input_values) for field in fields}
    if step["type"] == "offline_triage":
        resolved["ticket"] = resolved["ticket"].strip()
    return resolved


def execute_step(workflow, step_id, directory, input_values=None, outputs=None):
    """Execute exactly one selected step through Workflow Studio's real executor."""
    if not isinstance(workflow, dict) or not isinstance(workflow.get("steps"), list):
        raise TypeError("工作流必须包含步骤列表")
    if not isinstance(step_id, str):
        raise TypeError("步骤 ID 必须是字符串")
    step = next((item for item in workflow["steps"]
                 if isinstance(item, dict) and item.get("id") == step_id), None)
    if step is None:
        raise ValueError(f"未找到步骤：{step_id}")
    selected_workflow = {**workflow, "steps": [step]}
    validate_workflow(selected_workflow)
    if input_values is None:
        input_values = {}
    if not isinstance(input_values, dict):
        raise TypeError("步骤输入必须是 JSON 对象")
    if outputs is None:
        outputs = {}
    if not isinstance(outputs, dict):
        raise TypeError("之前步骤的输出必须是 JSON 对象")
    root = Path(directory).resolve(strict=True)
    started = perf_counter()
    try:
        output, _, _ = _execute_step(step, workflow, root, outputs, input_values)
    except Exception as exc:
        return {"stepId": step_id, "type": step["type"], "status": "error",
                "error": str(exc).strip() or type(exc).__name__,
                "elapsedMs": round((perf_counter() - started) * 1000, 2),
                "configuration": deepcopy(step)}
    return {"stepId": step_id, "type": step["type"], "status": "complete", "output": output,
            "elapsedMs": round((perf_counter() - started) * 1000, 2),
            "configuration": deepcopy(step)}


def execute_workflow(workflow, directory, on_event=lambda event: None, input_values=None):
    """Run workflow steps in order and report each real output to the callback."""
    validate_workflow(workflow)
    root = Path(directory).resolve(strict=True)
    outputs = {}
    client = None
    for step in workflow["steps"]:
        identifier = step["id"]
        started = perf_counter()
        try:
            resolved_input = _resolved_step_input(step, outputs, input_values)
        except Exception as exc:
            on_event({"step": identifier, "type": step["type"], "status": "error",
                      "input": None,
                      "duration_ms": round((perf_counter() - started) * 1000, 2),
                      "error": str(exc).strip() or type(exc).__name__})
            raise
        on_event({"step": identifier, "type": step["type"], "status": "running",
                  "input": deepcopy(resolved_input)})
        try:
            output, event, client = _execute_step(step, workflow, root, outputs, input_values, client)
        except Exception as exc:
            on_event({"step": identifier, "type": step["type"], "status": "error",
                      "input": deepcopy(resolved_input),
                      "duration_ms": round((perf_counter() - started) * 1000, 2),
                      "error": str(exc).strip() or type(exc).__name__})
            raise
        outputs[identifier] = output
        event["input"] = deepcopy(resolved_input)
        event["duration_ms"] = round((perf_counter() - started) * 1000, 2)
        on_event(event)
    return outputs


def _run_step_views(run):
    """Build ordered step details from current events or legacy output records."""
    steps = {}
    for event in run.get("events", []):
        if not isinstance(event, dict) or not isinstance(event.get("step"), str):
            continue
        steps[event["step"]] = event
    for identifier, output in run.get("outputs", {}).items():
        if identifier not in steps:
            steps[identifier] = {"step": identifier, "status": "complete", "output": output}
    return {
        identifier: {
            "input": deepcopy(event.get("input", event.get("inputs"))),
            "output": deepcopy(event.get("output")) if event.get("status") == "complete" else None,
            "status": event.get("status"),
            "duration_ms": event.get("duration_ms"),
            "error": event.get("error"),
        }
        for identifier, event in steps.items()
    }


def _run_comparison(first, second):
    first_steps = _run_step_views(first)
    second_steps = _run_step_views(second)
    step_ids = list(first_steps)
    step_ids.extend(identifier for identifier in second_steps if identifier not in first_steps)
    rows = []
    for identifier in step_ids:
        first_step = first_steps.get(identifier)
        second_step = second_steps.get(identifier)
        if first_step is None:
            change = "added"
        elif second_step is None:
            change = "removed"
        elif any(first_step[field] != second_step[field] for field in ("input", "output", "status", "error")):
            change = "changed"
        else:
            change = "same"
        duration_delta = None
        if (first_step is not None and second_step is not None
                and isinstance(first_step["duration_ms"], (int, float))
                and isinstance(second_step["duration_ms"], (int, float))):
            duration_delta = round(second_step["duration_ms"] - first_step["duration_ms"], 2)
        rows.append({"id": identifier, "change": change, "first": first_step,
                     "second": second_step, "duration_delta_ms": duration_delta})

    def run_summary(run):
        return {key: deepcopy(run.get(key)) for key in (
            "id", "workflow", "status", "createdAt", "inputs", "outputs", "duration_ms"
        )}

    return {"first": run_summary(first), "second": run_summary(second), "steps": rows}


def _row_inputs(workflow, original, mapping):
    names = workflow_inputs(workflow)
    if set(mapping) != set(names):
        raise ValueError("请为每个工作流输入映射一个 CSV 列")
    missing = [column for column in mapping.values() if column not in original]
    if missing:
        raise ValueError(f"未找到 CSV 列：{missing[0]}")
    return {name: original[column] for name, column in mapping.items()}


def _batch_export(batch, workflow):
    rows = batch["rows"]
    fields = list(dict.fromkeys(column for row in rows for column in row["original"]))
    outputs = []
    for step in workflow["steps"]:
        name = "output_" + step["id"]
        while name in fields or name in outputs:
            name = "output_" + name
        outputs.append(name)
    error_column = "error"
    while error_column in fields or error_column in outputs:
        error_column = "run_" + error_column
    fields.extend(outputs)
    fields.append(error_column)
    buffer = StringIO(newline="")
    writer = DictWriter(buffer, fieldnames=fields, extrasaction="ignore", lineterminator="\r\n")
    writer.writeheader()
    for row in rows:
        result = dict(row["original"])
        for step, column in zip(workflow["steps"], outputs):
            result[column] = row["outputs"].get(step["id"], "")
        result[error_column] = row.get("error", "")
        writer.writerow(result)
    return buffer.getvalue().encode("utf-8")


def _read_json(handler):
    length = int(handler.headers.get("Content-Length", "0"))
    if length < 1 or length > 1024 * 1024:
        raise ValueError("请求正文大小必须介于 1 字节和 1 MB 之间")
    return json.loads(handler.rfile.read(length))


def make_server(directory=".", port=8766, *, initial_full_runs=None):
    """Create the loopback-only Workflow Studio server."""
    root = Path(directory).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("所选路径必须是项目目录")
    host = str(ipaddress.IPv4Address(0x7F000001))
    published = PublishedWorkflowStore(root, execute_workflow)
    comparisons = ComparisonStore(root, execute_workflow)
    architecture_decisions = ArchitectureDecisionStore(root)
    batches = {}
    batch_runs = {}
    full_runs = {}
    canvas_workflows = CanvasWorkflowStore(root)
    workflow_templates = WorkflowTemplateStore(root, canvas_workflows)
    workflow_favorites = WorkflowFavoritesStore(root)
    canvas_runs = HumanApprovalRunStore(root)
    forms = WorkflowFormStore(root)
    for record in initial_full_runs or ():
        if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not record["id"]:
            raise ValueError("初始运行记录必须是包含 ID 的映射")
        full_runs[record["id"]] = deepcopy(record)
    state_lock = threading.RLock()

    def full_run_history():
        with state_lock:
            recent = sorted(full_runs.values(), key=lambda run: run["createdAt"], reverse=True)[:25]
            return deepcopy(recent)

    def batch_status(batch):
        statuses = {row["status"] for row in batch["rows"]}
        if "running" in statuses:
            return "running"
        if "queued" in statuses:
            return "queued"
        return "complete"

    def batch_view(batch):
        with state_lock:
            result = {key: value for key, value in batch.items() if key != "workflow"}
            result["status"] = batch_status(batch)
            return deepcopy(result)

    def canvas_run_view(record, detail=False):
        result = deepcopy(record)
        result.pop("checkpoint", None)
        result.pop("workflowDefinition", None)
        result["favorite"] = bool(record.get("starred", False))
        result["note"] = record.get("note", "")
        result.pop("starred", None)
        result["result_url"] = f"/runs/{record['id']}"
        result["detail_url"] = f"/runs/{record['id']}"
        result["api_url"] = f"/api/canvas/runs/{record['id']}"
        result["run_id"] = record["id"]
        if detail:
            result["workflow_name"] = record["workflow"]
            result["workflow"] = deepcopy(record["workflowDefinition"])
            result["cost_summary"] = summarize_run_cost(record)
        if not detail:
            for key in ("workflow", "inputs", "outputs", "events", "error"):
                result.pop(key, None)
            result["workflow"] = record["workflow"]
        return result

    def ensure_canvas_form(name, workflow):
        input_names = _canvas_form_inputs(workflow)
        if not input_names:
            return
        form_name = _CANVAS_FORM_PREFIX + name
        previous = {field.get("input"): field for field in forms.get(form_name)["fields"]}
        parameters = workflow.get("parameters", {})
        if not isinstance(parameters, dict):
            parameters = {}
        fields = []
        for input_name in input_names:
            saved = previous.get(input_name, {})
            parameter = parameters.get(input_name, {})
            if not isinstance(parameter, dict):
                parameter = {}
            if "description" in parameter:
                description = parameter["description"]
                if not isinstance(description, str):
                    description = ""
            else:
                description = saved.get("description") or "每行填写一项，工作流会按顺序逐项处理。"
            field = {
                "input": input_name,
                "type": "textarea",
                "label": saved.get("label") or ("名单" if len(input_names) == 1 else input_name),
                "description": description,
            }
            if "default" in saved:
                field["default"] = saved["default"]
            fields.append(field)
        form_parameters = {input_name: {"type": "string", "required": False}
                           for input_name in input_names}
        forms.save(form_name, {"parameters": form_parameters}, input_names, fields)

    def create_canvas_run(workflow, inputs, replay_of=None):
        now = datetime.now(timezone.utc).isoformat()
        run_id = uuid.uuid4().hex
        record = {
            "id": run_id, "workflow": workflow["name"], "workflowDefinition": workflow,
            "inputs": deepcopy(inputs), "status": "queued", "createdAt": now,
            "updatedAt": now, "events": [], "outputs": {}, "error": "",
            "pending_approval": None, "checkpoint": None,
        }
        if replay_of is not None:
            record["replayOf"] = replay_of
        with state_lock:
            canvas_runs.save(record)
        start_canvas_job(run_id)
        return record

    def run_canvas_job(run_id, checkpoint=None):
        with state_lock:
            record = canvas_runs.get(run_id)
            if record is None:
                return
            record.update(status="running", error="", updatedAt=datetime.now(timezone.utc).isoformat())
            if checkpoint is not None:
                record["checkpoint"] = deepcopy(checkpoint)
            canvas_runs.save(record)

        def record_event(event):
            with state_lock:
                current = canvas_runs.get(run_id)
                if current is None:
                    return
                current.setdefault("events", []).append(deepcopy(event))
                if (event.get("status") == "complete" and "step" in event
                        and event.get("root_step", event["step"]) == event["step"]):
                    current.setdefault("outputs", {})[event["step"]] = deepcopy(event.get("output"))
                if event.get("status") == "pending_approval":
                    current.update(
                        status="pending_approval",
                        pending_approval={
                            "step": event["step"],
                            "instructions": event["instructions"],
                            "fields": deepcopy(event["output"]),
                        },
                        checkpoint={"step": event["step"], "outputs": deepcopy(current.get("outputs", {}))},
                    )
                if event.get("status") == "pending_human_edit":
                    original = deepcopy(event.get("output", {}))
                    current.update(
                        status="pending_human_edit",
                        pending_human_edit={
                            "step": event["step"],
                            "instructions": event.get("instructions", ""),
                            "original": original,
                            "fields": deepcopy(original),
                        },
                        checkpoint={"step": event["step"], "outputs": deepcopy(current.get("outputs", {}))},
                    )
                current["updatedAt"] = datetime.now(timezone.utc).isoformat()
                canvas_runs.save(current)

        try:
            outputs = run_canvas_workflow(
                record["workflowDefinition"], record["inputs"], record_event,
                workspace_root=root, checkpoint=checkpoint, pause_on_approval=True,
            )
            with state_lock:
                current = canvas_runs.get(run_id)
                if current is not None:
                    current.update(status="complete", outputs=deepcopy(outputs), pending_approval=None,
                                   checkpoint=None, updatedAt=datetime.now(timezone.utc).isoformat())
                    canvas_runs.save(current)
        except ApprovalRequired as pending:
            with state_lock:
                current = canvas_runs.get(run_id)
                if current is not None:
                    current.update(
                        status="pending_approval",
                        outputs=deepcopy(pending.outputs),
                        pending_approval={"step": pending.step, "instructions": pending.instructions,
                                          "fields": deepcopy(pending.fields)},
                        checkpoint={"step": pending.step, "outputs": deepcopy(pending.outputs)},
                        updatedAt=datetime.now(timezone.utc).isoformat(),
                    )
                    canvas_runs.save(current)
        except HumanEditRequired as pending:
            with state_lock:
                current = canvas_runs.get(run_id)
                if current is not None:
                    original = deepcopy(pending.fields)
                    current.update(
                        status="pending_human_edit",
                        outputs=deepcopy(pending.outputs),
                        pending_human_edit={
                            "step": pending.step,
                            "instructions": pending.instructions,
                            "original": original,
                            "fields": deepcopy(original),
                        },
                        checkpoint={"step": pending.step, "outputs": deepcopy(pending.outputs)},
                        updatedAt=datetime.now(timezone.utc).isoformat(),
                    )
                    canvas_runs.save(current)
        except Exception as exc:
            message = str(exc).strip() or type(exc).__name__
            with state_lock:
                current = canvas_runs.get(run_id)
                if current is not None:
                    latest_node_event = next((event for event in reversed(current.get("events", []))
                                              if event.get("type") != "list_iteration_item"), None)
                    if latest_node_event and latest_node_event.get("status") == "running":
                        ended_at = datetime.now(timezone.utc)
                        started_at = latest_node_event["started_at"]
                        duration_ms = round(max(
                            0, (ended_at - datetime.fromisoformat(started_at)).total_seconds() * 1000
                        ), 2)
                        current.setdefault("events", []).append({
                            "step": latest_node_event["step"],
                            "type": latest_node_event["type"],
                            "status": "error",
                            "output": message[:500],
                            "error": message[:500],
                            "started_at": started_at,
                            "ended_at": ended_at.isoformat(timespec="milliseconds"),
                            "duration_ms": duration_ms,
                            "inputs": deepcopy(latest_node_event.get("inputs", {})),
                        })
                    current.update(status="error", error=message[:500], pending_approval=None,
                                   updatedAt=datetime.now(timezone.utc).isoformat())
                    canvas_runs.save(current)

    def start_canvas_job(run_id, checkpoint=None):
        threading.Thread(target=run_canvas_job, args=(run_id, checkpoint), daemon=True).start()

    def run_batch_rows(batch_id, indices):
        for index in indices:
            with state_lock:
                batch = batches[batch_id]
                row = batch["rows"][index]
                run_id = uuid.uuid4().hex
                row.update(status="running", outputs={}, error="", run_id=run_id,
                           run_url=f"/runs/{run_id}")
                batch_runs[run_id] = {"id": run_id, "status": "running", "workflow": batch["workflow"]["name"],
                                      "events": [], "outputs": {}, "error": ""}

            def record(event):
                with state_lock:
                    run = batch_runs[run_id]
                    run["events"].append(deepcopy(event))
                    if event.get("status") == "complete" and "step" in event:
                        run["outputs"][event["step"]] = event.get("output", "")
                        row["outputs"][event["step"]] = event.get("output", "")

            try:
                inputs = _row_inputs(batch["workflow"], row["original"], batch["mapping"])
                outputs = execute_workflow(batch["workflow"], root, record, input_values=inputs)
                with state_lock:
                    row.update(status="complete", outputs=outputs)
                    batch_runs[run_id].update(status="complete", outputs=deepcopy(outputs))
            except Exception as exc:
                message = str(exc).strip() or type(exc).__name__
                message = message[:240]
                with state_lock:
                    row.update(status="error", error=message)
                    batch_runs[run_id].update(status="error", error=message)
            finally:
                with state_lock:
                    batch["status"] = batch_status(batch)

    def start_batch(batch, indices):
        threading.Thread(target=run_batch_rows, args=(batch["id"], list(indices)), daemon=True).start()

    def new_batch(workflow, originals, mapping):
        validate_workflow(workflow)
        if not isinstance(mapping, dict) or any(not isinstance(key, str) or not isinstance(value, str)
                                                for key, value in mapping.items()):
            raise ValueError("映射必须将工作流输入对应到 CSV 列")
        names = workflow_inputs(workflow)
        if set(mapping) != set(names):
            raise ValueError("请为每个工作流输入映射一个 CSV 列")
        if not isinstance(originals, list) or not originals or len(originals) > 500:
            raise ValueError("CSV 行数必须介于 1 到 500 行之间")
        rows = []
        for index, original in enumerate(originals):
            if not isinstance(original, dict) or any(not isinstance(key, str) for key in original):
                raise ValueError(f"CSV 第 {index + 1} 行必须是列和值的映射")
            normalized = {key: "" if value is None else str(value) for key, value in original.items()}
            _row_inputs(workflow, normalized, mapping)
            rows.append({"index": index, "status": "queued", "original": normalized,
                         "outputs": {}, "error": "", "run_id": "", "run_url": ""})
        batch = {"id": uuid.uuid4().hex, "status": "queued", "mapping": dict(mapping),
                 "input_names": names, "step_ids": [step["id"] for step in workflow["steps"]],
                 "rows": rows, "workflow": deepcopy(workflow)}
        with state_lock:
            batches[batch["id"]] = batch
        start_batch(batch, range(len(rows)))
        return batch

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Host") not in {
                f"{host}:{self.server.server_port}", f"localhost:{self.server.server_port}"
            }:
                self._send(403, "text/plain; charset=utf-8", "主机地址无效".encode("utf-8"))
                return
            route = urlsplit(self.path)
            if route.path == "/":
                self._send(200, "text/html; charset=utf-8", _HTML.read_bytes())
            elif route.path == "/run-compare":
                self._send(200, "text/html; charset=utf-8", _RUN_COMPARE_HTML.read_bytes())
            elif route.path == "/architecture-compare":
                self._send(200, "text/html; charset=utf-8", _ARCHITECTURE_COMPARE_HTML.read_bytes())
            elif route.path == "/architecture-decisions" or re.fullmatch(
                r"/architecture-decisions/[a-f0-9]{32}", route.path
            ):
                self._send(200, "text/html; charset=utf-8", _DECISIONS_HTML.read_bytes())
            elif markdown_match := re.fullmatch(
                r"/architecture-decisions/([a-f0-9]{32})/markdown", route.path
            ):
                decision_id = markdown_match.group(1)
                try:
                    markdown = architecture_decisions.markdown(decision_id)
                except FileNotFoundError:
                    markdown = None
                if markdown is None:
                    self._json(404, {"error": "未找到架构决策记录"})
                else:
                    page = _architecture_decision_markdown_page(decision_id, markdown)
                    self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            elif print_match := re.fullmatch(
                r"/architecture-decisions/([a-f0-9]{32})/print", route.path
            ):
                decision = architecture_decisions.get(print_match.group(1))
                if decision is None:
                    self._json(404, {"error": "未找到架构决策记录"})
                else:
                    page = _architecture_decision_print_page(decision)
                    self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            elif share_match := re.fullmatch(
                r"/architecture-decisions/share/([a-f0-9]{32})", route.path
            ):
                if architecture_decisions.get(share_match.group(1)) is None:
                    self._json(404, {"error": "未找到架构决策记录"})
                else:
                    self._send(200, "text/html; charset=utf-8", _DECISION_SHARE_HTML.read_bytes())
            elif route.path == "/compare":
                self._send(200, "text/html; charset=utf-8", _COMPARE_HTML.read_bytes())
            elif route.path == "/canvas":
                self._send(200, "text/html; charset=utf-8", _CANVAS_HTML.read_bytes())
            elif route.path == "/workflow-forms/editor.js":
                self._send(200, "text/javascript; charset=utf-8", _FORM_EDITOR_JS.read_bytes())
            elif route.path == "/run-cost-view/view.js":
                self._send(200, "text/javascript; charset=utf-8", _RUN_COST_VIEW_JS.read_bytes())
            elif route.path.startswith("/forms/"):
                name = unquote(route.path.removeprefix("/forms/"))
                if name.startswith(_CANVAS_FORM_PREFIX):
                    canvas_name = name.removeprefix(_CANVAS_FORM_PREFIX)
                    try:
                        canvas_workflows.load(canvas_name)
                    except (FileNotFoundError, ValueError):
                        self._json(404, {"error": "未找到已保存的画布工作流"})
                    else:
                        if not forms.get(name)["fields"]:
                            self._json(404, {"error": "此工作流尚未配置运行表单"})
                        else:
                            self._send(200, "text/html; charset=utf-8", _FORM_HTML.read_bytes())
                elif not _WORKFLOW_NAME.fullmatch(name):
                    self._json(400, {"error": "工作流名称无效"})
                elif not self._saved_workflow_or_missing(name):
                    self._json(404, {"error": "未找到已保存的工作流"})
                elif not forms.get(name)["fields"]:
                    self._json(404, {"error": "此工作流尚未配置运行表单"})
                else:
                    self._send(200, "text/html; charset=utf-8", _FORM_HTML.read_bytes())
            elif route.path == "/api/workflow-forms/example":
                self._json(200, forms.install_example())
            elif route.path.startswith("/api/workflow-forms/"):
                preset_match = re.fullmatch(r"/api/workflow-forms/([^/]+)/presets", route.path)
                if preset_match is not None:
                    self._list_workflow_form_presets(unquote(preset_match.group(1)))
                else:
                    self._get_workflow_form(
                        unquote(route.path.removeprefix("/api/workflow-forms/"))
                    )
            elif route.path == "/api/canvas/example":
                self._json(200, load_canvas_workflow(
                    Path(__file__).parents[1] / "agent_architecture_lab" / "workflow_canvas" / "example.yaml"
                ))
            elif route.path == "/api/canvas/human-approval-example":
                self._json(200, load_canvas_workflow(
                    Path(__file__).parents[1] / "agent_architecture_lab" / "workflow_canvas" / "human_approval_example.yaml"
                ))
            elif route.path == "/api/canvas/human-edit-example":
                self._json(200, load_canvas_workflow(
                    Path(__file__).parents[1] / "examples" / "human_edit_step" / "notification-workflow.yaml"
                ))
            elif route.path == "/api/canvas/conditional-branches-example":
                self._json(200, {
                    "workflow": load_canvas_workflow(
                        Path(__file__).parents[1] / "examples" / "conditional_branches" / "order-routing.yaml"
                    ),
                    "inputs": {"order": {"id": "ORD-1001", "total": 1680}},
                })
            elif route.path == "/api/canvas/list-iteration-example":
                self._json(200, {
                    "workflow": load_canvas_workflow(
                        Path(__file__).parents[1] / "examples" / "list_iteration" / "name-receipts.yaml"
                    ),
                    "inputs": {"names": "林澄\n周可\n陈晓"},
                })
            elif route.path == "/api/canvas/starters":
                starters = list_workflow_starters()
                self._json(200, [{
                    "id": starter["id"],
                    "title": starter["title"],
                    "description": starter["purpose"],
                    "workflow": starter["workflow"],
                    "inputs": starter["input_examples"],
                } for starter in starters])
            elif route.path == "/api/canvas/workflows":
                self._json(200, canvas_workflows.list())
            elif route.path.startswith("/api/canvas/workflows/") and route.path.endswith("/export"):
                name = unquote(route.path.removeprefix("/api/canvas/workflows/").removesuffix("/export").rstrip("/"))
                try:
                    workflow = canvas_workflows.load(name)
                except (FileNotFoundError, ValueError):
                    self._json(404, {"error": "未找到已保存的画布工作流"})
                else:
                    filename = quote(f"{name}.yaml", safe="")
                    self._send(
                        200,
                        "application/yaml; charset=utf-8",
                        dump_canvas_workflow(workflow).encode("utf-8"),
                        extra={
                            "Content-Disposition": (
                                'attachment; filename="workflow.yaml"; '
                                f"filename*=UTF-8''{filename}"
                            )
                        },
                    )
            elif route.path == "/api/canvas/templates":
                self._json(200, workflow_templates.list())
            elif route.path.startswith("/api/canvas/templates/"):
                name = unquote(route.path.removeprefix("/api/canvas/templates/"))
                try:
                    template = workflow_templates.get(name)
                except (FileNotFoundError, ValueError):
                    self._json(404, {"error": "未找到工作流模板"})
                else:
                    self._json(200, template)
            elif route.path.startswith("/api/canvas/workflows/"):
                name = unquote(route.path.removeprefix("/api/canvas/workflows/"))
                try:
                    workflow = canvas_workflows.load(name)
                except (FileNotFoundError, ValueError):
                    self._json(404, {"error": "未找到已保存的画布工作流"})
                else:
                    self._json(200, workflow)
            elif route.path == "/api/canvas/runs":
                with state_lock:
                    records = canvas_runs.list()
                    self._json(200, [canvas_run_view(record) for record in records])
            elif route.path.startswith("/api/canvas/runs/") and route.path.endswith("/download"):
                run_id = route.path.removeprefix("/api/canvas/runs/").removesuffix("/download").rstrip("/")
                if not _RUN_ID.fullmatch(run_id):
                    self._json(400, {"error": "运行编号无效"})
                else:
                    with state_lock:
                        record = canvas_runs.get(run_id)
                    if record is None:
                        self._json(404, {"error": "未找到运行记录"})
                    else:
                        body = json.dumps(record, ensure_ascii=False, indent=2).encode("utf-8")
                        self._send(200, "application/json; charset=utf-8", body,
                                   extra={"Content-Disposition": f'attachment; filename="run-{run_id}.json"'})
            elif route.path.startswith("/api/canvas/runs/") and route.path.endswith("/export"):
                run_id = route.path.removeprefix("/api/canvas/runs/").removesuffix("/export").rstrip("/")
                export_format = parse_qs(route.query).get("format", [""])[0]
                if not _RUN_ID.fullmatch(run_id):
                    self._json(400, {"error": "运行编号无效"})
                elif export_format not in {"markdown", "csv"}:
                    self._json(400, {"error": "导出格式必须为 markdown 或 csv"})
                else:
                    with state_lock:
                        record = canvas_runs.get(run_id)
                    if record is None:
                        self._json(404, {"error": "未找到运行记录"})
                    else:
                        if export_format == "markdown":
                            body = export_markdown(record).encode("utf-8")
                            content_type, extension = "text/markdown; charset=utf-8", "md"
                        else:
                            body = ("\ufeff" + export_csv(record)).encode("utf-8")
                            content_type, extension = "text/csv; charset=utf-8", "csv"
                        self._send(200, content_type, body, extra={
                            "Content-Disposition": f'attachment; filename="run-{run_id}.{extension}"'
                        })
            elif route.path.startswith("/api/canvas/runs/"):
                run_id = route.path.removeprefix("/api/canvas/runs/")
                if not _RUN_ID.fullmatch(run_id):
                    self._json(400, {"error": "运行编号无效"})
                else:
                    with state_lock:
                        record = canvas_runs.get(run_id)
                    if record is None:
                        self._json(404, {"error": "未找到运行记录"})
                    else:
                        self._json(200, canvas_run_view(record, detail=True))
            elif route.path == "/api/example":
                self._json(200, load_workflow(Path(__file__).with_name("example.yaml")))
            elif route.path == "/api/workflow-gallery":
                self._json(200, list_gallery_workflows())
            elif route.path == "/api/workflow-starters":
                self._json(200, list_workflow_starters())
            elif route.path == "/api/files":
                self._json(200, self._files())
            elif route.path == "/api/workflows":
                self._json(200, self._workflows())
            elif route.path == "/api/workflow-favorites":
                self._json(200, workflow_favorites.list())
            elif route.path == "/api/full-runs":
                self._json(200, full_run_history())
            elif route.path == "/api/run-comparison":
                self._get_run_comparison(route.query)
            elif route.path == "/api/architectures":
                self._json(200, list_architectures())
            elif route.path == "/api/architecture-sample-run":
                try:
                    sample_run = json.loads(_ARCHITECTURE_SAMPLE_RUN.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    self._json(503, {"error": "本地实测样例暂不可用"})
                else:
                    self._json(200, sample_run)
            elif route.path == "/api/architecture-decisions":
                self._json(200, {"decisions": architecture_decisions.list()})
            elif route.path.startswith("/api/architecture-decisions/"):
                remainder = route.path.removeprefix("/api/architecture-decisions/")
                if remainder.endswith("/markdown"):
                    self._export_architecture_decision(
                        unquote(remainder.removesuffix("/markdown"))
                    )
                elif "/" not in remainder:
                    self._get_architecture_decision(unquote(remainder))
                else:
                    self._json(404, {"error": "未找到请求的接口"})
            elif route.path == "/api/architectures/compare":
                parameters = parse_qs(route.query)
                first = parameters.get("first", [""])[0]
                second = parameters.get("second", [""])[0]
                if not first or not second:
                    self._json(400, {"error": "请提供两个架构方案编号"})
                else:
                    try:
                        comparison = compare_architectures(first, second)
                    except ValueError as exc:
                        self._json(404, {"error": str(exc)})
                    else:
                        self._json(200, comparison)
            elif route.path.startswith("/api/architectures/"):
                identifier = unquote(route.path.removeprefix("/api/architectures/"))
                try:
                    architecture = get_architecture(identifier)
                except ValueError as exc:
                    self._json(404, {"error": str(exc)})
                else:
                    self._json(200, architecture)
            elif route.path.startswith("/api/workflows/"):
                self._get_workflow(unquote(route.path.removeprefix("/api/workflows/")))
            elif route.path == "/api/workflow-comparisons":
                self._json(200, comparisons.list())
            elif route.path.startswith("/api/workflow-comparisons/") and route.path.endswith("/export.md"):
                self._export_comparison(route.path.split("/")[3])
            elif route.path.startswith("/api/workflow-comparisons/"):
                self._get_comparison(route.path.removeprefix("/api/workflow-comparisons/"))
            elif route.path.startswith("/api/batches/") and route.path.endswith("/export.csv"):
                self._export_batch(route.path.split("/")[3])
            elif route.path.startswith("/api/batches/"):
                self._get_batch(route.path.removeprefix("/api/batches/"))
            elif route.path == "/api/published-workflows":
                self._json(200, [record["name"] for record in published.list()])
            elif route.path.startswith("/api/published-workflows/"):
                self._get_published(route.path.removeprefix("/api/published-workflows/"), route.query)
            elif route.path.startswith("/api/runs/"):
                run_id = unquote(route.path.removeprefix("/api/runs/"))
                with state_lock:
                    canvas_record = canvas_runs.get(run_id)
                if canvas_record is not None:
                    self._json(200, canvas_run_view(canvas_record, detail=True))
                else:
                    self._get_run(run_id)
            elif route.path.startswith("/runs/"):
                run_id = route.path.removeprefix("/runs/")
                with state_lock:
                    canvas_record = canvas_runs.get(run_id)
                if canvas_record is not None:
                    self._canvas_run_detail(canvas_record)
                else:
                    self._run_detail(run_id)
            elif route.path == "/api/open":
                self._open(parse_qs(route.query).get("path", [""])[0])
            else:
                self._json(404, {"error": "未找到请求的接口"})

        def do_POST(self):
            if self.headers.get("Host") not in {
                f"{host}:{self.server.server_port}", f"localhost:{self.server.server_port}"
            }:
                self._send(403, "text/plain; charset=utf-8", "主机地址无效".encode("utf-8"))
                return
            route = urlsplit(self.path)
            if route.path == "/api/architecture-decisions":
                try:
                    payload = _read_json(self)
                except (ValueError, UnicodeDecodeError):
                    self._json(400, {"error": "架构决策请求无效"})
                    return
                try:
                    self._create_architecture_decision(payload)
                except ValueError:
                    self._json(400, {"error": "架构决策信息无效"})
                return
            try:
                payload = _read_json(self)
                if route.path == "/api/workflow-favorites":
                    self._set_workflow_favorite(payload)
                elif route.path == "/api/workflows":
                    self._save_workflow(payload)
                elif route.path.startswith("/api/workflow-forms/") and route.path.endswith("/runs"):
                    name = unquote(route.path.removeprefix("/api/workflow-forms/").removesuffix("/runs").rstrip("/"))
                    self._run_workflow_form(name, payload)
                elif route.path.startswith("/api/canvas/workflows/") and route.path.endswith("/runs"):
                    name = unquote(route.path.removeprefix("/api/canvas/workflows/").removesuffix("/runs").rstrip("/"))
                    self._run_canvas_workflow_form(name, payload)
                elif route.path.startswith("/api/workflow-starters/") and route.path.endswith("/workflows"):
                    starter_id = unquote(route.path.removeprefix("/api/workflow-starters/").removesuffix("/workflows").rstrip("/"))
                    self._create_workflow_from_starter(starter_id, payload)
                elif route.path == "/api/canvas/workflows/import":
                    self._create_imported_canvas_workflow(payload)
                elif route.path == "/api/canvas/workflows":
                    self._save_canvas_workflow(payload)
                elif route.path == "/api/canvas/templates":
                    self._save_workflow_template(payload)
                elif route.path.startswith("/api/canvas/templates/") and route.path.endswith("/rename"):
                    name = unquote(route.path.removeprefix("/api/canvas/templates/").removesuffix("/rename").rstrip("/"))
                    self._rename_workflow_template(name, payload)
                elif route.path.startswith("/api/canvas/templates/") and route.path.endswith("/delete"):
                    name = unquote(route.path.removeprefix("/api/canvas/templates/").removesuffix("/delete").rstrip("/"))
                    self._delete_workflow_template(name)
                elif route.path.startswith("/api/canvas/templates/") and route.path.endswith("/workflows"):
                    name = unquote(route.path.removeprefix("/api/canvas/templates/").removesuffix("/workflows").rstrip("/"))
                    self._create_workflow_from_template(name, payload)
                elif re.fullmatch(r"/api/workflow-forms/[^/]+/presets", route.path):
                    match = re.fullmatch(r"/api/workflow-forms/([^/]+)/presets", route.path)
                    self._save_workflow_form_preset(unquote(match.group(1)), payload)
                elif route.path.startswith("/api/workflow-forms/"):
                    self._save_workflow_form(unquote(route.path.removeprefix("/api/workflow-forms/")), payload)
                elif route.path == "/api/run":
                    self._run(payload)
                elif route.path == "/api/step":
                    self._run_step(payload)
                elif route.path == "/api/batch":
                    self._create_batch(payload)
                elif route.path.startswith("/api/batches/") and route.path.endswith("/rerun"):
                    self._rerun_batch(route.path.split("/")[3], payload)
                elif self.path == "/api/canvas/import":
                    self._import_canvas(payload)
                elif self.path == "/api/canvas/export":
                    self._export_canvas(payload)
                elif self.path == "/api/canvas/run":
                    self._run_canvas(payload)
                elif route.path == "/api/canvas/runs":
                    self._create_canvas_run(payload)
                elif route.path.startswith("/api/canvas/runs/") and route.path.endswith("/notes"):
                    run_id = route.path.removeprefix("/api/canvas/runs/").removesuffix("/notes").rstrip("/")
                    self._update_canvas_run_notes(run_id, payload)
                elif route.path.startswith("/api/canvas/runs/") and route.path.endswith("/retry"):
                    run_id = route.path.removeprefix("/api/canvas/runs/").removesuffix("/retry").rstrip("/")
                    self._retry_canvas_run(run_id, payload)
                elif route.path.startswith("/api/canvas/runs/") and route.path.endswith("/replay"):
                    run_id = route.path.removeprefix("/api/canvas/runs/").removesuffix("/replay").rstrip("/")
                    self._replay_canvas_run(run_id, payload)
                elif route.path.startswith("/api/canvas/runs/") and route.path.endswith("/decision"):
                    run_id = route.path.removeprefix("/api/canvas/runs/").removesuffix("/decision").rstrip("/")
                    self._decide_canvas_run(run_id, payload)
                elif route.path == "/api/published-workflows":
                    self._publish_workflow(payload)
                elif route.path.startswith("/api/published-workflows/") and route.path.endswith("/runs"):
                    self._start_published_run(route.path.removeprefix("/api/published-workflows/").removesuffix("/runs").rstrip("/"), payload)
                else:
                    self._json(404, {"error": "未找到请求的接口"})
            except (ValueError, TypeError, yaml.YAMLError, UnicodeDecodeError) as exc:
                self._json(400, {"error": str(exc)})

        def do_PUT(self):
            if self.headers.get("Host") not in {
                f"{host}:{self.server.server_port}", f"localhost:{self.server.server_port}"
            }:
                self._send(403, "text/plain; charset=utf-8", "主机地址无效".encode("utf-8"))
                return
            route = urlsplit(self.path)
            match = re.fullmatch(
                r"/api/architecture-decisions/([a-f0-9]{32})/follow-up", route.path
            )
            if match is None:
                self._json(404, {"error": "未找到请求的接口"})
                return
            try:
                payload = _read_json(self)
                decision = architecture_decisions.update_follow_up(match.group(1), payload)
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                self._json(400, {"error": str(exc)})
                return
            except FileNotFoundError:
                self._json(404, {"error": "未找到架构决策记录"})
                return
            if decision is None:
                self._json(404, {"error": "未找到架构决策记录"})
            else:
                self._json(200, {"decision": decision})

        def do_PATCH(self):
            if self.headers.get("Host") not in {
                f"{host}:{self.server.server_port}", f"localhost:{self.server.server_port}"
            }:
                self._send(403, "text/plain; charset=utf-8", "主机地址无效".encode("utf-8"))
                return
            route = urlsplit(self.path)
            match = re.fullmatch(
                r"/api/workflow-forms/([^/]+)/presets/([^/]+)", route.path
            )
            if match is None:
                self._json(404, {"error": "未找到请求的接口"})
                return
            try:
                payload = _read_json(self)
                self._rename_workflow_form_preset(
                    unquote(match.group(1)), unquote(match.group(2)), payload
                )
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                self._json(400, {"error": str(exc)})

        def do_DELETE(self):
            if self.headers.get("Host") not in {
                f"{host}:{self.server.server_port}", f"localhost:{self.server.server_port}"
            }:
                self._send(403, "text/plain; charset=utf-8", "主机地址无效".encode("utf-8"))
                return
            route = urlsplit(self.path)
            match = re.fullmatch(
                r"/api/workflow-forms/([^/]+)/presets/([^/]+)", route.path
            )
            if match is None:
                self._json(404, {"error": "未找到请求的接口"})
                return
            self._delete_workflow_form_preset(
                unquote(match.group(1)), unquote(match.group(2))
            )

        def _create_architecture_decision(self, payload):
            fields = ("first", "second", "selected", "dimensions", "conclusion")
            if not isinstance(payload, dict) or any(field not in payload for field in fields):
                raise ValueError("请提供完整的架构决策信息")
            record = architecture_decisions.create(
                payload["first"], payload["second"], payload["selected"],
                payload["dimensions"], payload["conclusion"], payload.get("rationale", ""),
            )
            self._json(201, {"decision": record})

        def _get_architecture_decision(self, identifier):
            if not _RUN_ID.fullmatch(identifier):
                self._json(400, {"error": "架构决策记录编号无效"})
                return
            decision = architecture_decisions.get(identifier)
            if decision is None:
                self._json(404, {"error": "未找到架构决策记录"})
            else:
                self._json(200, {"decision": decision})

        def _export_architecture_decision(self, identifier):
            if not _RUN_ID.fullmatch(identifier):
                self._json(400, {"error": "架构决策记录编号无效"})
                return
            try:
                markdown = architecture_decisions.markdown(identifier)
            except FileNotFoundError:
                markdown = None
            if markdown is None:
                self._json(404, {"error": "未找到架构决策记录"})
                return
            self._send(
                200,
                "text/markdown; charset=utf-8",
                markdown.encode("utf-8"),
                extra={"Content-Disposition": f'attachment; filename="architecture-decision-{identifier}.md"'},
            )

        def _set_workflow_favorite(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供工作流收藏信息")
            kind = payload.get("kind")
            name = payload.get("name")
            favorite = payload.get("favorite")
            if type(favorite) is not bool:
                raise ValueError("favorite 必须是布尔值")
            if favorite:
                if kind == "workflow":
                    if not self._saved_workflow_or_missing(name):
                        self._json(404, {"error": "未找到已保存的工作流"})
                        return
                elif kind == "canvas":
                    try:
                        canvas_workflows.load(name)
                    except (FileNotFoundError, ValueError):
                        self._json(404, {"error": "未找到已保存的画布工作流"})
                        return
            self._json(200, workflow_favorites.set_favorite(kind, name, favorite))

        def _save_workflow_template(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供工作流模板")
            name = payload.get("name")
            workflow = payload.get("workflow")
            if not isinstance(workflow, dict):
                raise TypeError("请提供要保存的工作流")
            workflow_templates.save(name, workflow)
            self._json(200, {"name": name})

        def _rename_workflow_template(self, name, payload):
            if not isinstance(payload, dict) or not isinstance(payload.get("newName"), str):
                raise TypeError("请提供新的模板名称")
            try:
                workflow_templates.rename(name, payload["newName"])
            except FileNotFoundError:
                self._json(404, {"error": "未找到工作流模板"})
                return
            self._json(200, {"name": payload["newName"]})

        def _delete_workflow_template(self, name):
            try:
                workflow_templates.delete(name)
            except FileNotFoundError:
                self._json(404, {"error": "未找到工作流模板"})
                return
            self._json(200, {"name": name})

        def _create_workflow_from_template(self, template_name, payload):
            if not isinstance(payload, dict) or not isinstance(payload.get("name"), str):
                raise TypeError("请提供新工作流名称")
            try:
                workflow = workflow_templates.create_workflow(template_name, payload["name"])
            except FileNotFoundError:
                self._json(404, {"error": "未找到工作流模板"})
                return
            self._json(200, {"name": payload["name"], "workflow": workflow})

        def _files(self):
            names = []
            for current, dirs, files in os.walk(root, followlinks=False):
                current_path = Path(current)
                dirs[:] = sorted(name for name in dirs
                                 if name not in _IGNORED_DIRS and not name.startswith(".")
                                 and not (current_path / name).is_symlink())
                for filename in sorted(files):
                    path = current_path / filename
                    if path.suffix.lower() in _TEXT_SUFFIXES and not path.is_symlink():
                        names.append(path.relative_to(root).as_posix())
                        if len(names) == 500:
                            return names
            return names

        def _workflows(self):
            folder = root / _WORKFLOW_DIR
            if folder.is_symlink() or not folder.is_dir():
                return []
            return sorted(path.stem for path in folder.iterdir()
                          if path.is_file() and not path.is_symlink() and path.suffix in {".yaml", ".yml"})

        def _get_workflow(self, name):
            if not _WORKFLOW_NAME.fullmatch(name):
                self._json(400, {"error": "工作流名称无效"})
                return
            folder = root / _WORKFLOW_DIR
            if folder.is_symlink():
                self._json(404, {"error": "未找到工作流"})
                return
            path = folder / f"{name}.yaml"
            if not path.is_file() and (folder / f"{name}.yml").is_file():
                path = folder / f"{name}.yml"
            if not path.is_file() or path.is_symlink():
                self._json(404, {"error": "未找到工作流"})
                return
            try:
                self._json(200, load_workflow(path))
            except (OSError, TypeError, ValueError, yaml.YAMLError, RecursionError):
                self._json(422, {"error": "工作流 YAML 无效"})

        def _saved_workflow_or_missing(self, name):
            if not _WORKFLOW_NAME.fullmatch(name):
                return False
            folder = root / _WORKFLOW_DIR
            if folder.is_symlink():
                return False
            path = folder / f"{name}.yaml"
            if not path.is_file() and (folder / f"{name}.yml").is_file():
                path = folder / f"{name}.yml"
            return path.is_file() and not path.is_symlink()

        def _get_workflow_form(self, name):
            if name.startswith(_CANVAS_FORM_PREFIX):
                canvas_name = name.removeprefix(_CANVAS_FORM_PREFIX)
                try:
                    workflow = canvas_workflows.load(canvas_name)
                except (FileNotFoundError, ValueError):
                    self._json(404, {"error": "未找到已保存的画布工作流"})
                    return
                input_names = _canvas_form_inputs(workflow)
                config = forms.get(name)
                try:
                    preset_schema = self._workflow_form_preset_schema(
                        workflow, input_names, config["fields"], canvas=True
                    )
                    presets = self._public_workflow_form_presets(name)
                except ValueError as exc:
                    self._json(422, {"error": str(exc)})
                    return
                parameters = workflow.get("parameters", {})
                if not isinstance(parameters, dict):
                    parameters = {}
                saved_fields = {field.get("input"): field for field in config["fields"]}
                fields = []
                inputs = []
                for input_name in input_names:
                    parameter = parameters.get(input_name, {})
                    if not isinstance(parameter, dict):
                        parameter = {}
                    saved_field = saved_fields.get(input_name, {})
                    field = dict(saved_field)
                    description = parameter.get("description", field.get("description", ""))
                    field["description"] = description if isinstance(description, str) else ""
                    example = parameter.get("example")
                    if isinstance(example, str) and example:
                        field["example"] = example
                    else:
                        field.pop("example", None)
                    item = {
                        "name": input_name,
                        "type": "string",
                        "required": False,
                        "description": field["description"],
                    }
                    if "example" in field:
                        item["example"] = field["example"]
                    inputs.append(item)
                    fields.append(field)
                run_url = f"/api/canvas/workflows/{quote(canvas_name, safe='')}/runs"
                self._json(200, {"name": name, "workflow": workflow, "inputs": inputs,
                                 "fields": fields, "run_url": run_url,
                                 "preset_schema": preset_schema, "presets": presets})
                return
            if not self._saved_workflow_or_missing(name):
                self._json(404, {"error": "未找到已保存的工作流"})
                return
            workflow = self._saved_workflow(name)
            config = forms.get(name)
            parameters = workflow.get("parameters", {})
            try:
                preset_schema = self._workflow_form_preset_schema(
                    workflow, workflow_inputs(workflow), config["fields"]
                )
                presets = self._public_workflow_form_presets(name)
            except ValueError as exc:
                self._json(422, {"error": str(exc)})
                return
            inputs = []
            for input_name in workflow_inputs(workflow):
                parameter = parameters.get(input_name, {})
                item = {"name": input_name,
                        "type": parameter.get("type", "string"),
                        "required": parameter.get("required", "default" not in parameter),
                        "description": parameter.get("description", "")}
                if "default" in parameter:
                    item["default"] = parameter["default"]
                inputs.append(item)
            self._json(200, {"name": name, "workflow": workflow, "inputs": inputs,
                             "fields": config["fields"], "preset_schema": preset_schema,
                             "presets": presets})

        def _workflow_form_preset_schema(self, workflow, input_names, fields, *, canvas=False):
            parameters = workflow.get("parameters", {})
            if not isinstance(parameters, dict):
                parameters = {}
            saved_fields = {
                field.get("input"): field
                for field in fields
                if isinstance(field, dict) and isinstance(field.get("input"), str)
            }
            schema = []
            for input_name in input_names:
                field = saved_fields.get(input_name)
                if field is None:
                    continue
                parameter = parameters.get(input_name, {})
                if not isinstance(parameter, dict):
                    parameter = {}
                schema.append({
                    "name": input_name,
                    "label": field.get("label"),
                    "type": field.get("type"),
                    "required": False if canvas else parameter.get(
                        "required", "default" not in parameter
                    ),
                    "options": field.get("options", []),
                })
            return schema

        def _public_workflow_form_presets(self, name):
            return [
                {key: record[key] for key in ("id", "name", "schema", "values")}
                for record in forms.list_presets(name)
            ]

        def _workflow_form_preset_context(self, name):
            if name.startswith(_CANVAS_FORM_PREFIX):
                canvas_name = name.removeprefix(_CANVAS_FORM_PREFIX)
                try:
                    workflow = canvas_workflows.load(canvas_name)
                except (FileNotFoundError, ValueError):
                    self._json(404, {"error": "未找到已保存的画布工作流"})
                    return None
                input_names = _canvas_form_inputs(workflow)
                canvas = True
            else:
                if not _WORKFLOW_NAME.fullmatch(name):
                    self._json(400, {"error": "工作流名称无效"})
                    return None
                if not self._saved_workflow_or_missing(name):
                    self._json(404, {"error": "未找到已保存的工作流"})
                    return None
                try:
                    workflow = self._saved_workflow(name)
                    input_names = workflow_inputs(workflow)
                except (OSError, TypeError, ValueError, yaml.YAMLError, RecursionError):
                    self._json(422, {"error": "工作流 YAML 无效"})
                    return None
                canvas = False
            try:
                fields = forms.get(name)["fields"]
                schema = self._workflow_form_preset_schema(
                    workflow, input_names, fields, canvas=canvas
                )
            except ValueError as exc:
                self._json(422, {"error": str(exc)})
                return None
            return {"workflow": workflow, "input_names": input_names,
                    "fields": fields, "schema": schema, "canvas": canvas}

        def _list_workflow_form_presets(self, name):
            if self._workflow_form_preset_context(name) is None:
                return
            try:
                presets = self._public_workflow_form_presets(name)
            except ValueError as exc:
                self._json(422, {"error": str(exc)})
                return
            self._json(200, {"presets": presets})

        def _save_workflow_form_preset(self, name, payload):
            if not isinstance(payload, dict) or "name" not in payload or "values" not in payload:
                raise ValueError("请提供预设名称和值")
            context = self._workflow_form_preset_context(name)
            if context is None:
                return
            preset = forms.save_preset(
                name, payload["name"], context["schema"], payload["values"]
            )
            self._json(201, {"preset": {key: preset[key] for key in
                                         ("id", "name", "schema", "values")}})

        def _rename_workflow_form_preset(self, name, old_name, payload):
            if not isinstance(payload, dict) or "name" not in payload:
                raise ValueError("请提供新的预设名称")
            context = self._workflow_form_preset_context(name)
            if context is None:
                return
            try:
                preset = forms.rename_preset(name, old_name, payload["name"])
            except ValueError as exc:
                status = 404 if str(exc) == "预设不存在" else 400
                self._json(status, {"error": str(exc)})
                return
            self._json(200, {"preset": {key: preset[key] for key in
                                         ("id", "name", "schema", "values")}})

        def _delete_workflow_form_preset(self, name, preset_name):
            if self._workflow_form_preset_context(name) is None:
                return
            try:
                deleted = forms.delete_preset(name, preset_name)
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
                return
            if not deleted:
                self._json(404, {"error": "预设不存在"})
                return
            self._json(200, {"deleted": True})

        def _save_workflow_form(self, name, payload):
            if not isinstance(payload, dict) or not isinstance(payload.get("fields"), list):
                raise TypeError("请提供表单字段列表")
            if name.startswith(_CANVAS_FORM_PREFIX):
                canvas_name = name.removeprefix(_CANVAS_FORM_PREFIX)
                try:
                    workflow = canvas_workflows.load(canvas_name)
                except (FileNotFoundError, ValueError):
                    self._json(404, {"error": "未找到已保存的画布工作流"})
                    return
                input_names = _canvas_form_inputs(workflow)
                parameters = {input_name: {"type": "string", "required": False}
                              for input_name in input_names}
                result = forms.save(name, {"parameters": parameters}, input_names, payload["fields"])
                self._json(200, result)
                return
            if not self._saved_workflow_or_missing(name):
                self._json(404, {"error": "请先保存工作流"})
                return
            workflow = self._saved_workflow(name)
            result = forms.save(name, workflow, workflow_inputs(workflow), payload["fields"])
            self._json(200, result)

        def _run_workflow_form(self, name, payload):
            if not isinstance(payload, dict):
                raise TypeError("请填写运行表单")
            if not self._saved_workflow_or_missing(name):
                self._json(404, {"error": "未找到已保存的工作流"})
                return
            workflow = self._saved_workflow(name)
            config = forms.get(name)
            if not config["fields"]:
                self._json(409, {"error": "此工作流尚未配置运行表单"})
                return
            inputs = map_form_inputs(workflow, workflow_inputs(workflow),
                                     config["fields"], payload.get("inputs", {}))
            run_id = uuid.uuid4().hex
            record = {"id": run_id, "workflow": workflow["name"], "status": "running",
                      "createdAt": datetime.now(timezone.utc).isoformat(), "inputs": deepcopy(inputs),
                      "outputs": {}, "events": [], "error": ""}
            started = perf_counter()
            with state_lock:
                full_runs[run_id] = record
                while len(full_runs) > 25:
                    oldest = min(full_runs, key=lambda key: full_runs[key]["createdAt"])
                    del full_runs[oldest]

            def record_event(event):
                with state_lock:
                    record["events"].append(deepcopy(event))
                    if event.get("status") == "complete" and event.get("step"):
                        record["outputs"][event["step"]] = deepcopy(event.get("output", ""))

            try:
                outputs = execute_workflow(workflow, root, record_event, input_values=inputs)
                with state_lock:
                    record.update(status="complete", outputs=deepcopy(outputs),
                                  duration_ms=round((perf_counter() - started) * 1000, 2))
            except Exception as exc:
                message = str(exc).strip() or type(exc).__name__
                with state_lock:
                    record.update(status="error", error=message[:500],
                                  duration_ms=round((perf_counter() - started) * 1000, 2))
            self._json(201, {"run_id": run_id, "result_url": f"/runs/{run_id}"})

        def _run_canvas_workflow_form(self, name, payload):
            if not isinstance(payload, dict):
                raise TypeError("请填写运行表单")
            try:
                workflow = canvas_workflows.load(name)
            except (FileNotFoundError, ValueError):
                self._json(404, {"error": "未找到已保存的画布工作流"})
                return
            form_name = _CANVAS_FORM_PREFIX + name
            config = forms.get(form_name)
            input_names = _canvas_form_inputs(workflow)
            if not config["fields"] or not input_names:
                self._json(409, {"error": "此画布工作流尚未配置运行表单"})
                return
            parameters = {input_name: {"type": "string", "required": False}
                          for input_name in input_names}
            inputs = map_form_inputs({"parameters": parameters}, input_names,
                                     config["fields"], payload.get("inputs", {}))
            record = create_canvas_run(workflow, inputs)
            self._json(201, {"run_id": record["id"], "result_url": f"/runs/{record['id']}"})

        def _save_workflow(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供工作流和文件名")
            name = payload.get("name")
            workflow = validate_workflow(payload.get("workflow"))
            if not isinstance(name, str) or not _WORKFLOW_NAME.fullmatch(name):
                raise ValueError("文件名只能包含字母、数字、下划线或连字符")
            folder = root / _WORKFLOW_DIR
            if folder.is_symlink():
                raise ValueError("工作流目录不能是符号链接")
            folder.mkdir(exist_ok=True)
            path = folder / f"{name}.yaml"
            if path.is_symlink():
                raise ValueError("不能覆盖符号链接")
            path.write_text(dump_workflow(workflow), encoding="utf-8")
            self._json(200, {"name": name})

        def _publish_workflow(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供接口名称和工作流")
            workflow_name = payload.get("workflowName", payload.get("source_workflow"))
            workflow = payload.get("workflow")
            if workflow is None:
                if not isinstance(workflow_name, str) or not _WORKFLOW_NAME.fullmatch(workflow_name):
                    raise ValueError("请选择已保存的工作流，或提供工作流定义")
                folder = root / _WORKFLOW_DIR
                if folder.is_symlink():
                    raise ValueError("工作流目录不能是符号链接")
                path = folder / f"{workflow_name}.yaml"
                if not path.is_file() and (folder / f"{workflow_name}.yml").is_file():
                    path = folder / f"{workflow_name}.yml"
                if not path.is_file() or path.is_symlink():
                    raise ValueError("未找到工作流")
                workflow = load_workflow(path)
            else:
                workflow = validate_workflow(workflow)
                if workflow_name is not None and (not isinstance(workflow_name, str)
                                                   or not _WORKFLOW_NAME.fullmatch(workflow_name)):
                    raise ValueError("源工作流名称无效")
            record = published.publish(payload.get("name"), workflow, workflow_name)
            self._json(200, record)

        def _get_published(self, route, query):
            parts = [unquote(part) for part in route.split("/") if part]
            if not parts:
                self._json(404, {"error": "未找到已发布的工作流"})
                return
            record = published.get(parts[0])
            if record is None:
                self._json(404, {"error": "未找到已发布的工作流"})
                return
            if len(parts) == 1:
                self._json(200, record)
            elif len(parts) == 2 and parts[1] == "runs":
                try:
                    limit = max(1, min(100, int(parse_qs(query).get("limit", ["20"])[0])))
                except ValueError:
                    limit = 20
                self._json(200, published.history(record["name"], limit))
            elif len(parts) == 2 and parts[1] == "openapi.json":
                self._json(200, openapi_document(record, f"http://127.0.0.1:{self.server.server_port}"))
            else:
                self._json(404, {"error": "未找到请求的接口"})

        def _get_run(self, run_id):
            with state_lock:
                record = deepcopy(full_runs.get(run_id))
            record = record or published.get_run(run_id) or comparisons.get_run(run_id)
            if record is None:
                self._json(404, {"error": "未找到运行记录"})
            else:
                self._json(200, record)

        def _get_run_comparison(self, query):
            parameters = parse_qs(query)
            first_id = parameters.get("first", [""])[0]
            second_id = parameters.get("second", [""])[0]
            if not _RUN_ID.fullmatch(first_id) or not _RUN_ID.fullmatch(second_id):
                self._json(400, {"error": "请选择两次有效的工作流运行"})
                return
            if first_id == second_id:
                self._json(400, {"error": "请选择两次不同的运行"})
                return
            with state_lock:
                first = deepcopy(full_runs.get(first_id))
                second = deepcopy(full_runs.get(second_id))
                if first is None:
                    first = canvas_runs.get(first_id)
                if second is None:
                    second = canvas_runs.get(second_id)
            if first is None or second is None:
                self._json(404, {"error": "未找到所选运行记录"})
                return
            if first.get("workflow") != second.get("workflow"):
                self._json(409, {"error": "只能比较同一工作流的运行"})
                return
            self._json(200, _run_comparison(first, second))

        def _create_canvas_run(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供工作流映射")
            workflow = validate_canvas_workflow(payload.get("workflow"))
            inputs = payload.get("inputs", {})
            if not isinstance(inputs, dict):
                raise TypeError("工作流输入必须是 JSON 对象")
            record = create_canvas_run(workflow, inputs)
            self._json(202, canvas_run_view(record))

        def _replay_canvas_run(self, run_id, payload):
            if not _RUN_ID.fullmatch(run_id):
                self._json(400, {"error": "无效的运行编号"})
                return
            if not isinstance(payload, dict):
                raise TypeError("请提供重新运行的输入")
            with state_lock:
                source = canvas_runs.get(run_id)
            if source is None:
                self._json(404, {"error": "未找到原运行记录"})
                return
            workflow = validate_canvas_workflow(source.get("workflowDefinition"))
            inputs = payload.get("inputs", source.get("inputs", {}))
            if not isinstance(inputs, dict):
                raise TypeError("工作流输入必须是 JSON 对象")
            json.dumps(inputs, ensure_ascii=False)
            record = create_canvas_run(workflow, inputs, replay_of=run_id)
            self._json(202, canvas_run_view(record))

        def _update_canvas_run_notes(self, run_id, payload):
            if not _RUN_ID.fullmatch(run_id):
                self._json(400, {"error": "无效的运行编号"})
                return
            if not isinstance(payload, dict):
                raise TypeError("请提供运行星标和备注")
            favorite = payload.get("favorite")
            note = payload.get("note")
            if type(favorite) is not bool:
                raise ValueError("favorite 必须是布尔值")
            if not isinstance(note, str):
                raise ValueError("note 必须是字符串")
            if len(note) > 2000:
                raise ValueError("备注最多 2000 个字符")
            with state_lock:
                record = canvas_runs.update_notes(run_id, starred=favorite, note=note)
            if record is None:
                self._json(404, {"error": "未找到运行记录"})
            else:
                self._json(200, canvas_run_view(record, detail=True))

        def _save_canvas_workflow(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供画布工作流名称和配置")
            workflow = validate_canvas_workflow(payload.get("workflow"))
            saved = canvas_workflows.save(payload.get("name"), workflow)
            ensure_canvas_form(payload["name"], saved)
            self._json(200, {"name": payload["name"]})

        def _create_workflow_from_starter(self, starter_id, payload):
            if not isinstance(payload, dict) or not isinstance(payload.get("name"), str):
                raise TypeError("请提供新工作流名称")
            starter = next((entry for entry in list_workflow_starters()
                            if entry["id"] == starter_id), None)
            if starter is None:
                self._json(404, {"error": "未找到工作流示例"})
                return
            name = payload["name"]
            workflow = deepcopy(starter["workflow"])
            workflow["name"] = name
            saved = canvas_workflows.create(name, workflow)
            ensure_canvas_form(name, saved)
            self._json(201, {"name": name, "workflow": saved})

        def _decide_canvas_run(self, run_id, payload):
            if not _RUN_ID.fullmatch(run_id):
                self._json(400, {"error": "无效的运行编号"})
                return
            if not isinstance(payload, dict) or payload.get("action") not in {"approve", "reject", "continue"}:
                raise ValueError("操作必须是 approve、reject 或 continue")
            action = payload["action"]
            with state_lock:
                record = canvas_runs.get(run_id)
                if record is None:
                    self._json(404, {"error": "未找到运行记录"})
                    return
                if record.get("status") == "pending_human_edit" and record.get("pending_human_edit"):
                    pending = record["pending_human_edit"]
                    if action != "continue":
                        raise ValueError("人工编辑内容请使用 continue 操作")
                    fields = payload.get("fields")
                    if not isinstance(fields, dict) or set(fields) != set(pending["fields"]):
                        raise ValueError("提交内容必须包含全部且仅包含待编辑字段")
                    json.dumps(fields, ensure_ascii=False)
                    checkpoint = record.get("checkpoint") or {
                        "step": pending["step"], "outputs": record.get("outputs", {})
                    }
                    checkpoint = {
                        **checkpoint,
                        "submitted_fields": deepcopy(fields),
                        "original_fields": deepcopy(pending["original"]),
                    }
                    record.update(
                        status="running",
                        decision={"action": "continue", "original_fields": deepcopy(pending["original"]),
                                  "fields": deepcopy(fields)},
                        pending_human_edit=None, checkpoint=checkpoint, error="",
                        updatedAt=datetime.now(timezone.utc).isoformat(),
                    )
                    canvas_runs.save(record)
                    response = canvas_run_view(record)
                elif record.get("status") != "pending_approval" or not record.get("pending_approval"):
                    self._json(409, {"error": "此运行当前没有可处理的人工步骤"})
                    return
                elif action not in {"approve", "reject"}:
                    raise ValueError("待审核内容请使用 approve 或 reject 操作")
                else:
                    pending = record["pending_approval"]
                    if action == "reject":
                        record.update(status="rejected", decision={"action": "reject"},
                                      pending_approval=None, checkpoint=None,
                                      updatedAt=datetime.now(timezone.utc).isoformat())
                        record.setdefault("events", []).append({
                            "step": pending["step"], "type": "approval", "status": "rejected",
                            "output": deepcopy(pending["fields"]),
                        })
                        canvas_runs.save(record)
                        response = canvas_run_view(record)
                    else:
                        fields = payload.get("fields", pending["fields"])
                        if not isinstance(fields, dict) or set(fields) != set(pending["fields"]):
                            raise ValueError("批准内容必须包含全部且仅包含待审核字段")
                        json.dumps(fields, ensure_ascii=False)
                        checkpoint = record.get("checkpoint") or {"step": pending["step"], "outputs": record.get("outputs", {})}
                        checkpoint = {**checkpoint, "approved_fields": deepcopy(fields)}
                        record.update(status="running", decision={"action": "approve", "fields": deepcopy(fields)},
                                      pending_approval=None, checkpoint=checkpoint, error="",
                                      updatedAt=datetime.now(timezone.utc).isoformat())
                        canvas_runs.save(record)
                        response = canvas_run_view(record)
            if action in {"approve", "continue"}:
                start_canvas_job(run_id, checkpoint)
            self._json(202 if action in {"approve", "continue"} else 200, response)

        def _retry_canvas_run(self, run_id, payload):
            if not _RUN_ID.fullmatch(run_id):
                self._json(400, {"error": "无效的运行编号"})
                return
            if not isinstance(payload, dict):
                raise TypeError("请提供失败步骤及其输入")
            step = payload.get("step")
            input_overrides = payload.get("inputs", {})
            if not isinstance(step, str) or not _STEP_ID.fullmatch(step):
                raise ValueError("请选择有效的失败步骤")
            if not isinstance(input_overrides, dict):
                raise TypeError("失败步骤输入必须是 JSON 对象")
            json.dumps(input_overrides, ensure_ascii=False)

            with state_lock:
                source = canvas_runs.get(run_id)
                if source is None:
                    self._json(404, {"error": "未找到运行记录"})
                    return
                if source.get("status") != "error":
                    self._json(409, {"error": "只能从失败的运行步骤重新执行"})
                    return
                failure = next((event for event in reversed(source.get("events", []))
                                if event.get("step") == step and event.get("status") == "error"), None)
                if failure is None:
                    self._json(409, {"error": "此运行中没有该步骤的失败记录"})
                    return

                workflow = validate_canvas_workflow(source.get("workflowDefinition"))
                checkpoint = prepare_step_retry_checkpoint(
                    workflow, source.get("outputs", {}), step, input_overrides
                )
                now = datetime.now(timezone.utc).isoformat()
                new_id = uuid.uuid4().hex
                reused_events = []
                completed_steps = set(checkpoint.get("outputs", {}))
                for event in source.get("events", []):
                    if (event.get("status") == "complete"
                            and event.get("root_step", event.get("step")) in completed_steps):
                        reused = deepcopy(event)
                        reused["reused"] = True
                        reused_events.append(reused)
                record = {
                    "id": new_id,
                    "workflow": workflow["name"],
                    "workflowDefinition": workflow,
                    "inputs": deepcopy(source.get("inputs", {})),
                    "outputs": deepcopy(checkpoint.get("outputs", {})),
                    "status": "queued",
                    "createdAt": now,
                    "updatedAt": now,
                    "events": reused_events,
                    "error": "",
                    "pending_approval": None,
                    "checkpoint": deepcopy(checkpoint),
                    "retryOf": run_id,
                    "retryStep": step,
                    "retryInputs": deepcopy(input_overrides),
                }
                canvas_runs.save(record)
            start_canvas_job(new_id, checkpoint)
            self._json(202, canvas_run_view(record))

        def _saved_workflow(self, name):
            if not isinstance(name, str) or not _WORKFLOW_NAME.fullmatch(name):
                raise ValueError("请选择已保存的工作流")
            folder = root / _WORKFLOW_DIR
            if folder.is_symlink():
                raise ValueError("工作流目录不能是符号链接")
            path = folder / f"{name}.yaml"
            if not path.is_file() and (folder / f"{name}.yml").is_file():
                path = folder / f"{name}.yml"
            if not path.is_file() or path.is_symlink():
                raise ValueError(f"未找到已保存的工作流：{name}")
            return load_workflow(path)

        def _create_comparison(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请选择两个已保存的工作流，并提供共享输入文本")
            left_name = payload.get("left_name")
            right_name = payload.get("right_name")
            shared_input = payload.get("shared_input")
            if not isinstance(shared_input, str):
                raise TypeError("共享输入必须是文本")
            left_workflow = self._saved_workflow(left_name)
            right_workflow = self._saved_workflow(right_name)
            result = comparisons.compare(left_name, left_workflow, right_name, right_workflow, shared_input)
            self._json(201, result)

        def _get_comparison(self, comparison_id):
            parts = [unquote(part) for part in comparison_id.split("/") if part]
            if not parts:
                self._json(404, {"error": "未找到比较记录"})
                return
            comparison = comparisons.get(parts[0])
            if comparison is None:
                self._json(404, {"error": "未找到比较记录"})
            elif len(parts) == 2 and parts[1] == "save":
                self._json(405, {"error": "请使用 POST 保存比较结果"})
            elif len(parts) == 1:
                self._json(200, comparison)
            else:
                self._json(404, {"error": "未找到请求的接口"})

        def _save_comparison(self, comparison_id, payload):
            if not isinstance(payload, dict) or not isinstance(payload.get("name"), str):
                raise TypeError("请填写比较名称")
            comparison = comparisons.save(comparison_id, payload["name"])
            if comparison is None:
                self._json(404, {"error": "未找到比较记录"})
            else:
                self._json(200, comparison)

        def _export_comparison(self, comparison_id):
            body = comparisons.export_markdown(comparison_id)
            if body is None:
                self._json(404, {"error": "未找到比较记录"})
                return
            self._send(200, "text/markdown; charset=utf-8", body.encode("utf-8"),
                       extra={"Content-Disposition": f'attachment; filename="comparison-{comparison_id}.md"'})

        def _start_published_run(self, name, payload):
            if not isinstance(payload, dict):
                raise TypeError("输入必须是对象")
            record = published.start_run(unquote(name), payload.get("inputs", {}))
            if record is None:
                self._json(404, {"error": "未找到已发布的工作流"})
                return
            self._json(202, {"run_id": record["run_id"], "status": record["status"],
                             "result_url": f"/api/runs/{record['run_id']}"})

        def _run(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("工作流必须是映射对象")
            workflow = validate_workflow(payload.get("workflow"))
            inputs = payload.get("inputs", {})
            if not isinstance(inputs, dict):
                raise TypeError("工作流输入必须是 JSON 对象")
            run_id = uuid.uuid4().hex
            record = {"id": run_id, "workflow": workflow["name"], "status": "running",
                      "createdAt": datetime.now(timezone.utc).isoformat(), "inputs": deepcopy(inputs),
                      "outputs": {}, "events": [], "error": ""}
            started = perf_counter()
            with state_lock:
                full_runs[run_id] = record
                while len(full_runs) > 25:
                    oldest = min(full_runs, key=lambda key: full_runs[key]["createdAt"])
                    del full_runs[oldest]
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()

            def send(event):
                if event.get("step"):
                    with state_lock:
                        record["events"].append(deepcopy(event))
                        if event.get("status") == "complete":
                            record["outputs"][event["step"]] = event.get("output", "")
                self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()

            send({"status": "started", "runId": run_id})
            try:
                outputs = execute_workflow(workflow, root, send, input_values=inputs)
                with state_lock:
                    record.update(status="complete", outputs=deepcopy(outputs),
                                  duration_ms=round((perf_counter() - started) * 1000, 2))
                send({"status": "finished"})
            except Exception as exc:
                message = str(exc).strip() or type(exc).__name__
                with state_lock:
                    record.update(status="error", error=message,
                                  duration_ms=round((perf_counter() - started) * 1000, 2))
                try:
                    send({"status": "error", "error": message})
                except (BrokenPipeError, ConnectionResetError):
                    pass
            self.close_connection = True

        def _run_step(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供工作流、步骤 ID 和输入对象")
            result = execute_step(payload.get("workflow"), payload.get("stepId"), root,
                                  payload.get("inputs", {}), payload.get("outputs", {}))
            self._json(200, result)

        def _create_batch(self, payload):
            if not isinstance(payload, dict):
                raise ValueError("请提供工作流、CSV 行和列映射")
            batch = new_batch(payload.get("workflow"), payload.get("rows"), payload.get("mapping"))
            self._json(202, batch_view(batch))

        def _get_batch(self, batch_id):
            with state_lock:
                batch = batches.get(batch_id)
            if batch is None:
                self._json(404, {"error": "未找到批次记录"})
                return
            self._json(200, batch_view(batch))

        def _rerun_batch(self, batch_id, payload):
            if not isinstance(payload, dict) or not isinstance(payload.get("indices"), list):
                raise ValueError("请选择要重新运行的行")
            with state_lock:
                batch = batches.get(batch_id)
                if batch is None:
                    self._json(404, {"error": "未找到批次记录"})
                    return
                indices = payload["indices"]
                if not indices or any(type(index) is not int or index < 0 or index >= len(batch["rows"])
                                      for index in indices):
                    raise ValueError("请选择有效的行号以重新运行")
                indices = list(dict.fromkeys(indices))
                if any(batch["rows"][index]["status"] in {"queued", "running"} for index in indices):
                    raise ValueError("请等待所选行运行结束后再重新运行")
                for index in indices:
                    batch["rows"][index].update(status="queued", outputs={}, error="", run_id="", run_url="")
                batch["status"] = "queued"
            start_batch(batch, indices)
            self._json(202, batch_view(batch))

        def _export_batch(self, batch_id):
            with state_lock:
                batch = batches.get(batch_id)
                snapshot = deepcopy(batch) if batch is not None else None
            if snapshot is None:
                self._json(404, {"error": "未找到批次记录"})
                return
            body = _batch_export(snapshot, snapshot["workflow"])
            self._send(200, "text/csv; charset=utf-8", body,
                       extra={"Content-Disposition": f'attachment; filename="batch-{batch_id}.csv"'})

        def _run_detail(self, run_id):
            if not _RUN_ID.fullmatch(run_id):
                self._json(400, {"error": "运行编号无效"})
                return
            with state_lock:
                run = deepcopy(batch_runs.get(run_id))
                if run is None:
                    run = deepcopy(full_runs.get(run_id))
            if run is None:
                run = comparisons.get_run(run_id)
            if run is None:
                self._json(404, {"error": "未找到运行记录"})
                return
            import html
            sections = []
            for event in run.get("events", []):
                if event.get("step") and event.get("status") == "complete":
                    sections.append(f'<section><h2>{html.escape(event["step"])}</h2>'
                                    f'<pre>{html.escape(str(event.get("output", "")))}</pre></section>')
            if run.get("error"):
                sections.append(f'<p class="error">{html.escape(run["error"])}</p>')
            body = ("<!doctype html><html lang=\"zh-CN\"><meta charset=\"utf-8\"><title>工作流运行结果</title>"
                    "<style>body{font:15px/1.5 system-ui;max-width:900px;margin:36px auto;padding:0 18px;color:#172521}"
                    "section{border:1px solid #d7e1dc;border-radius:8px;padding:14px;margin:12px 0}"
                    "pre{white-space:pre-wrap;overflow-wrap:anywhere}.error{color:#a33e43}</style>"
                    f'<p><a href="/">返回工作流工作台</a></p><h1>{html.escape(run["workflow"])} · 运行结果</h1>'
                    f'<p>状态：{html.escape(run["status"])}</p>{"".join(sections)}'
                    f'<p><a href="/api/runs/{html.escape(run["id"])}">查看运行数据</a></p></html>')
            self._send(200, "text/html; charset=utf-8", body.encode("utf-8"))

        def _canvas_run_detail(self, record):
            import html

            run_id = json.dumps(record["id"])
            pending = record.get("pending_human_edit") or record.get("pending_approval")
            editing = bool(record.get("pending_human_edit"))
            initial_content = ""
            initial_status = "运行详情正在加载。"
            if pending:
                initial_status = "状态：待人工编辑" if editing else "状态：待人工确认"
                fields = []
                if editing:
                    fields.append('<h3>原始内容</h3>')
                for name, value in pending["fields"].items():
                    field_id = html.escape(name, quote=True)
                    display = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
                    if editing:
                        original = pending.get("original", pending["fields"]).get(name)
                        original = original if isinstance(original, str) else json.dumps(original, ensure_ascii=False, indent=2)
                        fields.append(f'<h4>字段：{html.escape(name)}</h4><pre class="original">{html.escape(original)}</pre>')
                    fields.append(f'<label for="field-{field_id}">{html.escape(name)}</label>')
                    fields.append(f'<textarea id="field-{field_id}">{html.escape(display)}</textarea>')
                initial_content = (
                    f'<section class="review"><h2>{"待编辑内容" if editing else "待审核内容"}</h2>'
                    f'<p>{html.escape(pending["instructions"])}</p>{"".join(fields)}</section>'
                )
            body = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>工作流运行详情</title>
<style>body{{font:15px/1.55 system-ui,sans-serif;max-width:900px;margin:32px auto;padding:0 18px;color:#172033}}a{{color:#2458b5}}section,.review{{border:1px solid #d7dfeb;border-radius:9px;padding:14px;margin:14px 0}}pre,textarea{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7fb;padding:12px;border-radius:6px;width:100%;box-sizing:border-box}}textarea{{min-height:150px;font:inherit}}#runNote{{min-height:90px}}#runNotes label{{display:block;margin-top:10px}}button{{padding:9px 13px;border:1px solid #bcc8d9;border-radius:7px;background:white;cursor:pointer;margin:8px 8px 0 0}}button.primary{{background:#2458b5;color:white;border-color:#2458b5}}button.reject{{color:#a12f36}}.muted{{color:#65728a}}.error{{color:#a12f36}}.comparison{{border:1px solid #dce5f0;border-radius:8px;background:#f7f9fc;padding:10px;margin:8px 0;color:#34435e}}.comparison p{{margin:3px 0}}.comparison strong{{color:#192a45}}.iterations{{width:100%;border-collapse:collapse;margin-top:10px}}.iterations th,.iterations td{{border:1px solid #d7dfeb;padding:8px;text-align:left;vertical-align:top;white-space:pre-wrap;overflow-wrap:anywhere}}.iterations th{{background:#f5f7fb}}.iterations td:last-child{{min-width:220px}}.timeline-node{{border:1px solid #d7dfeb;border-radius:9px;padding:12px 14px;margin:12px 0}}.timeline-node summary{{cursor:pointer;list-style-position:inside}}.timeline-node summary strong{{margin-right:5px}}.timeline-node pre{{margin-bottom:8px}}.step-guidance{{background:#f7f9fc}}.step-guidance h3{{margin:4px 0}}.step-guidance p{{white-space:pre-wrap;overflow-wrap:anywhere;margin:0 0 10px}}.usage-summary{{background:#f7f9fc}}.usage-controls{{display:flex;align-items:center;gap:10px;flex-wrap:wrap}}.usage-controls select{{font:inherit;padding:7px;border:1px solid #bcc8d9;border-radius:6px}}.usage-total{{font-size:1.15rem;font-weight:650}}.usage-table{{width:100%;border-collapse:collapse;margin-top:12px}}.usage-table th,.usage-table td{{border:1px solid #d7dfeb;padding:9px;text-align:left;vertical-align:top;overflow-wrap:anywhere}}.usage-table th{{background:#eef2f8}}.usage-table td:nth-child(2){{max-width:220px}}.usage-source{{color:#53627a;font-size:.92rem}}.download{{display:inline-block;padding:9px 13px;border:1px solid #bcc8d9;border-radius:7px;text-decoration:none;background:white;margin:8px 0}}</style>
<p><a href="/canvas">返回工作流画布</a></p><h1 id="title">工作流运行</h1><p id="status" class="muted">{html.escape(initial_status)}</p>
<section id="runNotes" aria-label="运行星标和备注"><h2>星标与备注</h2><button id="favoriteToggle" type="button" aria-pressed="false">☆ 标记为星标</button><label for="runNote">运行备注</label><textarea id="runNote" maxlength="2000" placeholder="记录这个运行的效果、偏差或其他观察。"></textarea><button id="saveRunNotes" class="primary" type="button">保存备注</button><span id="notesStatus" class="muted" aria-live="polite"></span></section>
<section id="runCostSummary" hidden aria-live="polite"></section>
<main id="content">{initial_content}</main>
<script src="/run-cost-view/view.js"></script>
<script>
const runId={run_id};
const statusEl=document.getElementById("status"), content=document.getElementById("content");
const favoriteButton=document.getElementById("favoriteToggle"), noteInput=document.getElementById("runNote"), notesStatus=document.getElementById("notesStatus");
let currentFavorite=false, noteDirty=false, stepUsageSort="cost";
function node(tag,text,cls){{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el;}}
function display(value){{return typeof value==="string"?value:JSON.stringify(value,null,2)??"无输出";}}
function timeLabel(value){{if(!value)return "—";const date=new Date(value);return Number.isNaN(date.getTime())?value:date.toLocaleString("zh-CN");}}
function durationLabel(value){{return typeof value==="number"?`${{Math.round(value)}} 毫秒`:"运行中";}}
function inputSummary(value){{const text=typeof value==="string"?value:JSON.stringify(value);return text.length>100?text.slice(0,97)+"…":text;}}
function statusLabel(status){{return ({{queued:"排队中",running:"运行中",pending_approval:"待人工确认",pending_human_edit:"待人工编辑",complete:"已完成",rejected:"已拒绝",error:"失败",skipped:"未执行（未选中分支）"}})[status]||status||"未知";}}
function operatorLabel(operator){{return ({{equals:"等于",contains:"包含",greater_than:"大于"}})[operator]||operator;}}
function usageSummaryFromEvents(events){{
 const steps=(events||[]).filter(event=>event&&event.status==="complete"&&event.model_usage&&event.step).map(event=>({{step:event.step,...event.model_usage}}));
 const totals={{input_tokens:0,output_tokens:0,total_tokens:0}};let cost=0,unpriced=[];
 for(const row of steps){{for(const field of Object.keys(totals))if(Number.isInteger(row[field])&&row[field]>=0)totals[field]+=row[field];
  if(Number.isFinite(row.estimated_cost_usd)&&row.estimated_cost_usd>=0)cost+=row.estimated_cost_usd;else unpriced.push(row.step);}}
 totals.currency="USD";totals.estimated_cost_usd=unpriced.length?null:cost;
 return {{steps,totals,unpriced_steps:unpriced}};
}}
function tokenLabel(value){{return Number.isInteger(value)?value.toLocaleString("zh-CN"):"—";}}
function costLabel(value,currency="USD"){{return Number.isFinite(value)?new Intl.NumberFormat("en-US",{{style:"currency",currency,maximumFractionDigits:10}}).format(value):"无法估价";}}
function usageSourceLabel(source){{return source==="api"?"接口返回用量":source==="estimate"?"按内容估算用量":source||"未提供用量来源";}}
function renderUsageSummary(data){{
 const summary=data.cost_summary||usageSummaryFromEvents(data.events||[]),steps=Array.isArray(summary.steps)?summary.steps:[],totals=summary.totals||{{}};
 const section=node("section",undefined,"usage-summary");section.id="stepUsageSummary";section.appendChild(node("h2","步骤用量与费用"));
 const cost=totals.estimated_cost_usd,currency=totals.currency||"USD";
 section.appendChild(node("p",`预计总费用：${{costLabel(cost,currency)}}${{cost===null?"（部分步骤缺少价格，无法完整汇总）":""}}` ,"usage-total"));
 section.appendChild(node("p",`总用量：输入 ${{tokenLabel(totals.input_tokens)}} · 输出 ${{tokenLabel(totals.output_tokens)}} · 合计 ${{tokenLabel(totals.total_tokens)}} tokens`));
 if(Array.isArray(summary.unpriced_steps)&&summary.unpriced_steps.length)section.appendChild(node("p",`无法估价的步骤：${{summary.unpriced_steps.join("、")}}`,"usage-source"));
 section.appendChild(node("p","费用按各步骤输入与输出 token 数乘以对应的每百万 token 单价估算。用量来源和价目来源列出在下表；供应商实际账单可能因缓存、折扣或价格变动而不同。","usage-source"));
 const controls=node("div",undefined,"usage-controls"),label=node("label","按步骤排序：");label.htmlFor="usageSort";const select=node("select");select.id="usageSort";
 for(const [value,title] of [["cost","预计费用（从高到低）"],["tokens","总 token（从高到低）"],["step","步骤名称"]]){{const option=node("option",title);option.value=value;select.appendChild(option);}}
 select.value=stepUsageSort;controls.append(label,select);section.appendChild(controls);
 const table=node("table",undefined,"usage-table");table.id="usageRows";const head=node("thead"),header=node("tr");
 for(const title of ["步骤","模型","输入 / 输出 token","总 token","预计费用","用量来源","单价与价格来源"])header.appendChild(node("th",title));head.appendChild(header);table.appendChild(head);
 const body=node("tbody");table.appendChild(body);
 function renderRows(){{
  body.replaceChildren();const sorted=steps.slice().sort((a,b)=>{{
   if(stepUsageSort==="tokens")return (Number(b.total_tokens)||0)-(Number(a.total_tokens)||0)||String(a.step).localeCompare(String(b.step),"zh-CN");
   if(stepUsageSort==="step")return String(a.step).localeCompare(String(b.step),"zh-CN");
   const left=Number.isFinite(a.estimated_cost_usd)?a.estimated_cost_usd:-1,right=Number.isFinite(b.estimated_cost_usd)?b.estimated_cost_usd:-1;
   return right-left||String(a.step).localeCompare(String(b.step),"zh-CN");
  }});
  if(!sorted.length){{const row=node("tr");const cell=node("td","本次运行没有可汇总的模型用量");cell.colSpan=7;row.appendChild(cell);body.appendChild(row);return;}}
  for(const item of sorted){{const row=node("tr");row.appendChild(node("td",item.step||"—"));row.appendChild(node("td",item.model||"—"));
   row.appendChild(node("td",`${{tokenLabel(item.input_tokens)}} / ${{tokenLabel(item.output_tokens)}}`));row.appendChild(node("td",tokenLabel(item.total_tokens)));
   row.appendChild(node("td",costLabel(item.estimated_cost_usd,item.currency||currency)));
   const usage=node("td",undefined,"usage-source");usage.appendChild(node("span",usageSourceLabel(item.source)));if(item.execution)usage.appendChild(node("div",item.execution==="api"?"真实 API 调用":"离线预览"));row.appendChild(usage);
   const rate=node("td",undefined,"usage-source");
   if(Number.isFinite(item.input_usd_per_million_tokens)&&Number.isFinite(item.output_usd_per_million_tokens))rate.appendChild(node("span",`输入 ${{item.input_usd_per_million_tokens}} / 输出 ${{item.output_usd_per_million_tokens}} USD / 百万 token`));else rate.appendChild(node("span","未找到该模型的价格"));
   rate.appendChild(node("div",item.pricing_source||"价格来源：未提供"));row.appendChild(rate);body.appendChild(row);
  }}
 }}
 select.addEventListener("change",()=>{{stepUsageSort=select.value;renderRows();}});renderRows();section.appendChild(table);content.appendChild(section);
}}
async function reload(){{
 const response=await fetch(`/api/canvas/runs/${{runId}}`);const data=await response.json();
 if(!response.ok)throw new Error(data.error||"无法读取运行详情");
 currentFavorite=data.favorite===true;favoriteButton.setAttribute("aria-pressed",String(currentFavorite));favoriteButton.textContent=currentFavorite?"★ 取消星标":"☆ 标记为星标";
 if(!noteDirty)noteInput.value=typeof data.note==="string"?data.note:"";
 document.getElementById("title").textContent=`${{data.workflow_name||data.workflow&&data.workflow.name||"工作流"}} · 运行详情`;
 statusEl.textContent=`状态：${{statusLabel(data.status)}}${{data.error?" · "+data.error:""}}`;
 RunCostView.render(document.getElementById("runCostSummary"),data.cost_summary);
 content.replaceChildren();
 if(data.retryOf){{
  const lineage=node("section",undefined,"review");
  lineage.appendChild(node("h2",`重试步骤：${{data.retryStep||"未知步骤"}}`));
  lineage.appendChild(node("p","本次运行沿用了原运行参数，从所选失败步骤重新执行；该步骤成功后会继续执行后续步骤。"));
  const source=node("a",`查看原失败运行 ${{data.retryOf}}`);
  source.href=`/runs/${{encodeURIComponent(data.retryOf)}}`;
  lineage.appendChild(source);content.appendChild(lineage);
 }}
 if(data.replayOf){{
  const lineage=node("section",undefined,"review");
  lineage.appendChild(node("h2","由历史运行完整重跑"));
  lineage.appendChild(node("p","本次运行使用编辑后的输入从头执行，没有复用原运行的步骤结果。"));
  const source=node("a",`返回原运行 ${{data.replayOf}}`);
  source.href=`/runs/${{encodeURIComponent(data.replayOf)}}`;
  const compare=node("a","比较两次运行结果");
  compare.href=`/run-compare?first=${{encodeURIComponent(data.replayOf)}}&second=${{encodeURIComponent(data.id)}}`;
  lineage.append(source,node("span"," · "),compare);content.appendChild(lineage);
 }}
 const replay=node("section",undefined,"review");
 replay.appendChild(node("h2","复制输入并重新运行"));
 replay.appendChild(node("p","以下是本次运行使用的完整输入。检查或修改 JSON 后，将基于本次运行保存的工作流版本完整创建一条新运行记录。"));
 const replayLabel=node("label","工作流输入（JSON）");replayLabel.htmlFor="replayInputs";replay.appendChild(replayLabel);
 const replayInput=node("textarea");replayInput.id="replayInputs";
 replayInput.setAttribute("aria-label","重新运行的工作流输入（JSON）");
 const sourceInputs=data.inputs&&typeof data.inputs==="object"&&!Array.isArray(data.inputs)?data.inputs:{{}};
 replayInput.value=JSON.stringify(sourceInputs,null,2);replay.appendChild(replayInput);
 const replayMessage=node("p","");replayMessage.className="error";
 const replayButton=node("button","检查输入并重新运行","primary");
 replayButton.addEventListener("click",async()=>{{
  replayButton.disabled=true;replayMessage.textContent="正在创建独立的新运行…";
  try{{
   const inputs=JSON.parse(replayInput.value);
   if(!inputs||typeof inputs!=="object"||Array.isArray(inputs))throw new Error("工作流输入必须是 JSON 对象。");
   const response=await fetch(`/api/canvas/runs/${{runId}}/replay`,{{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify({{inputs}})}});
   const result=await response.json();if(!response.ok)throw new Error(result.error||"无法创建新运行。");
   const replayId=result.run_id||result.id;if(!replayId)throw new Error("服务未返回新运行编号。");
   replayMessage.className="muted";replayMessage.textContent="已创建独立的完整运行记录。";
   const resultLink=node("a",`查看新运行 ${{replayId}}`);resultLink.href=`/runs/${{encodeURIComponent(replayId)}}`;
   replay.appendChild(resultLink);
  }}catch(error){{replayMessage.textContent=error.message;replayButton.disabled=false;}}
 }});
 replay.append(replayMessage,replayButton);content.appendChild(replay);
 const workflowNodeById=new Map((data.workflow?.nodes||[]).map(item=>[item.id,item]));
 const editing=!!data.pending_human_edit,pending=data.pending_human_edit||data.pending_approval;
 if(pending){{
  const review=node("section",undefined,"review");review.appendChild(node("h2",`${{editing?"待人工编辑":"待人工确认"}}：${{pending.step}}`));
  review.appendChild(node("p",pending.instructions));const fields={{}};
  if(editing)review.appendChild(node("h3","原始内容"));
  for(const [name,value] of Object.entries(pending.fields)){{const original=(pending.original||pending.fields)[name];const label=node("label",name);label.htmlFor=`field-${{name}}`;if(editing){{review.appendChild(node("h4",`字段：${{name}}`));review.appendChild(node("pre",display(original),"original"));}}const input=node("textarea");input.id=`field-${{name}}`;input.value=display(value);review.append(label,input);fields[name]={{input,original}};}}
  const message=node("p","");message.className="error";
  async function decide(action,includeFields=false){{try{{const payload={{action}};if(includeFields){{const values={{}};for(const [name,field] of Object.entries(fields)){{const text=field.input.value;values[name]=typeof field.original==="string"?text:JSON.parse(text);}}payload.fields=values;}}
   const result=await fetch(`/api/canvas/runs/${{runId}}/decision`,{{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify(payload)}});
   const responseBody=await result.json();if(!result.ok)throw new Error(responseBody.error||"审核失败");await reload();
  }}catch(error){{message.textContent=error.message;}}}}
  if(editing){{const next=node("button","继续执行","primary");next.addEventListener("click",()=>decide("continue",true));review.append(message,next);}}
  else{{const approve=node("button","批准","primary");approve.addEventListener("click",()=>decide("approve"));
   const edit=node("button","修改后批准","primary");edit.addEventListener("click",()=>decide("approve",true));
   const reject=node("button","拒绝执行","reject");reject.addEventListener("click",()=>decide("reject"));review.append(message,approve,edit,reject);}}content.appendChild(review);
 }}
 const failedEvent=[...(data.events||[])].reverse().find(event=>event.step&&event.status==="error");
 if(data.status==="error"&&failedEvent){{
  const retry=node("section",undefined,"review"),retryTitle=node("h2",`从失败步骤重新运行：${{failedEvent.step}}`);
  retry.appendChild(retryTitle);retry.appendChild(node("p","工作流输入参数会沿用原运行参数。检查并修改本步骤的完整输入后启动；该步骤成功后会继续执行后续步骤。此前已完成的上游步骤会沿用原结果，本次重试会创建一条独立运行记录。"));
  const label=node("label","步骤输入（JSON）");label.htmlFor="retryInputs";retry.appendChild(label);
  const input=node("textarea");input.id="retryInputs";input.value=JSON.stringify(failedEvent.inputs||{{}},null,2);input.setAttribute("aria-label","失败步骤输入（JSON）");retry.appendChild(input);
  const retryMessage=node("p","");retryMessage.className="error";
  const retryButton=node("button","从此步骤重新运行","primary");
  retryButton.addEventListener("click",async()=>{{
   retryButton.disabled=true;retryMessage.textContent="正在创建新运行…";
   try{{const inputs=JSON.parse(input.value);if(!inputs||typeof inputs!=="object"||Array.isArray(inputs))throw new Error("步骤输入必须是 JSON 对象。");
    const response=await fetch(`/api/canvas/runs/${{runId}}/retry`,{{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify({{step:failedEvent.step,inputs}})}});
    const result=await response.json();if(!response.ok)throw new Error(result.error||"无法重新运行失败步骤。");
    const retryId=result.run_id||result.id;if(!retryId)throw new Error("服务未返回新运行编号。");
    window.location.href=`/runs/${{encodeURIComponent(retryId)}}`;
   }}catch(error){{retryMessage.textContent=error.message;retryButton.disabled=false;}}
  }});
  retry.append(retryMessage,retryButton);content.appendChild(retry);
 }}
 const download=node("a","下载完整运行记录");download.className="download";download.href=`/api/canvas/runs/${{runId}}/download`;download.download=`run-${{runId}}.json`;content.appendChild(download);
 for(const [label,format,extension] of [["导出 Markdown","markdown","md"],["导出 CSV","csv","csv"]]){{const link=node("a",label);link.className="download";link.href=`/api/canvas/runs/${{runId}}/export?format=${{format}}`;link.download=`run-${{runId}}.${{extension}}`;content.appendChild(link);}}
 renderUsageSummary(data);
 const grouped=new Map();for(const event of data.events||[]){{if(!event.step||event.type==="list_iteration_item")continue;const existing=grouped.get(event.step);if(existing)existing.latest=event;else grouped.set(event.step,{{first:event,latest:event}});}}
 for(const entry of grouped.values()){{const first=entry.first,event=entry.latest,inputs=event.inputs!==undefined?event.inputs:(first.inputs||{{}});
  const output=event.output!==undefined?event.output:(event.iterations!==undefined?event.iterations:(event.error||event.message||"无输出"));
  const details=node("details",undefined,"timeline-node"),summary=node("summary");
  summary.appendChild(node("strong",event.step));summary.appendChild(node("span",`· ${{event.reused?"沿用上次结果":statusLabel(event.status)}} · ${{durationLabel(event.duration_ms)}} · ${{timeLabel(event.started_at||first.started_at)}}`));
  summary.appendChild(node("p",`输入摘要：${{inputSummary(inputs)}}`,"muted"));details.appendChild(summary);
  details.appendChild(node("p",`开始：${{timeLabel(event.started_at||first.started_at)}} · 结束：${{timeLabel(event.ended_at)}} · 耗时：${{durationLabel(event.duration_ms)}}`,"muted"));
  const workflowNode=workflowNodeById.get(event.step);
  const guidance=workflowNode?[["操作说明",workflowNode.operation_note],["准备事项",workflowNode.preparation],["预期结果",workflowNode.expected_result]].filter(([,value])=>typeof value==="string"&&value.trim()):[];
  if(guidance.length){{const section=node("section",undefined,"step-guidance");for(const [label,value] of guidance){{section.appendChild(node("h3",label));section.appendChild(node("p",value));}}details.appendChild(section);}}
  details.appendChild(node("h3","完整输入"));details.appendChild(node("pre",display(inputs)));
  if(event.type==="list_iteration"){{const items=Array.isArray(event.iterations)?event.iterations:[];if(!items.length){{details.appendChild(node("p",event.status==="complete"?"无待处理项":"等待列表项开始处理。","muted"));}}
   else{{const table=node("table",undefined,"iterations"),head=node("thead"),header=node("tr");for(const title of ["原始序号","输入","状态","输出"])header.appendChild(node("th",title));head.appendChild(header);table.appendChild(head);const body=node("tbody");
    for(const item of items){{const row=node("tr");row.appendChild(node("td",item.index==null?"—":String(item.index)));row.appendChild(node("td",display(item.input)));row.appendChild(node("td",statusLabel(item.status)));row.appendChild(node("td",item.status==="error"?(item.error||"该项处理失败"):display(item.output!==undefined?item.output:item.outputs)));body.appendChild(row);}}table.appendChild(body);details.appendChild(table);}}}}
  else if(event.comparison){{const result=event.comparison,comparison=node("div",undefined,"comparison");comparison.appendChild(node("p",`比较字段：${{result.field}}`));comparison.appendChild(node("p",`实际值：${{result.field_available===false?"未提供":display(result.actual)}}`));comparison.appendChild(node("p",`比较规则：${{operatorLabel(result.operator)}} ${{display(result.expected)}}`));comparison.appendChild(node("p",`判断结果：条件${{result.matched?"成立":"不成立"}}`));comparison.appendChild(node("p",`已选择：${{result.branch==="true"?"条件成立出口":"默认出口"}}`));details.appendChild(comparison);}}
  else if(event.type==="human_edit"&&event.status==="complete"){{details.appendChild(node("h3","原始内容"));details.appendChild(node("pre",display(event.original_output)));details.appendChild(node("h3","提交内容"));details.appendChild(node("pre",display(event.edited_output)));}}
  const copy=node("button","复制节点输出");copy.addEventListener("click",async()=>{{try{{await navigator.clipboard.writeText(display(output));copy.textContent="已复制";}}catch(error){{statusEl.textContent="复制失败，请手动选择下方输出。";statusEl.className="error";}}}});
  details.appendChild(node("h3","节点输出"));details.appendChild(copy);details.appendChild(node("pre",display(output)));content.appendChild(details);
 }}
 if(data.status==="running"||data.status==="queued")setTimeout(()=>reload().catch(showError),1200);
}}
noteInput.addEventListener("input",()=>{{noteDirty=true;notesStatus.textContent="备注尚未保存。";notesStatus.className="muted";}});
async function saveRunNotes(favorite=currentFavorite){{
 favoriteButton.disabled=true;noteInput.disabled=true;document.getElementById("saveRunNotes").disabled=true;notesStatus.textContent="正在保存…";
 try{{const response=await fetch(`/api/canvas/runs/${{runId}}/notes`,{{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify({{favorite,note:noteInput.value}})}});
  const result=await response.json();if(!response.ok)throw new Error(result.error||"无法保存星标和备注。");
  currentFavorite=result.favorite===true;favoriteButton.setAttribute("aria-pressed",String(currentFavorite));favoriteButton.textContent=currentFavorite?"★ 取消星标":"☆ 标记为星标";
  if(typeof result.note==="string")noteInput.value=result.note;noteDirty=false;notesStatus.textContent="已保存。";notesStatus.className="muted";
 }}catch(error){{notesStatus.textContent=error.message;notesStatus.className="error";}}
 finally{{favoriteButton.disabled=false;noteInput.disabled=false;document.getElementById("saveRunNotes").disabled=false;}}
}}
favoriteButton.addEventListener("click",()=>saveRunNotes(!currentFavorite));
document.getElementById("saveRunNotes").addEventListener("click",()=>saveRunNotes());
function showError(error){{statusEl.textContent=error.message;statusEl.className="error";}}
reload().catch(showError);
</script></html>"""
            self._send(200, "text/html; charset=utf-8", body.encode("utf-8"))

        def _import_canvas(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供工作流 YAML 或配置")
            if isinstance(payload.get("yaml"), str):
                source = payload["yaml"]
            elif isinstance(payload.get("workflow"), dict):
                source = payload["workflow"]
            else:
                raise TypeError("请提供工作流 YAML 或配置")
            preview = inspect_canvas_import(source)
            if preview["errors"]:
                self._json(400, {"error": preview["errors"][0], "errors": preview["errors"]})
                return
            self._json(200, preview)

        def _create_imported_canvas_workflow(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供新工作流名称和配置")
            name = payload.get("name")
            workflow = copy_canvas_for_import(payload.get("workflow"), name)
            try:
                saved = canvas_workflows.create(name, workflow)
            except ValueError as error:
                if str(error) == "同名工作流已存在":
                    self._json(409, {"error": str(error)})
                    return
                raise
            ensure_canvas_form(name, saved)
            self._json(201, {"name": name, "workflow": saved})

        def _export_canvas(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供工作流映射")
            workflow = validate_canvas_workflow(payload.get("workflow"))
            self._json(200, {"yaml": dump_canvas_workflow(workflow)})

        def _run_canvas(self, payload):
            if not isinstance(payload, dict):
                raise TypeError("请提供工作流映射")
            workflow = validate_canvas_workflow(payload.get("workflow"))
            inputs = payload.get("inputs", {})
            if not isinstance(inputs, dict):
                raise TypeError("工作流输入必须是 JSON 对象")
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()

            def send(event):
                self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()

            try:
                run_canvas_workflow(workflow, inputs, send)
                send({"status": "finished"})
            except (OSError, ValueError, RuntimeError, yaml.YAMLError) as exc:
                try:
                    send({"status": "error", "error": str(exc)})
                except (BrokenPipeError, ConnectionResetError):
                    pass
            self.close_connection = True

        def _open(self, value):
            try:
                path = _confined_path(root, value, must_exist=True)
                if not path.is_file() or path.suffix.lower() != ".md":
                    raise ValueError("未找到 Markdown 输出文件")
                content = path.read_bytes()
            except (OSError, ValueError):
                self._json(404, {"error": "未找到 Markdown 输出文件"})
                return
            self._send(200, "text/markdown; charset=utf-8", content,
                       extra={"Content-Disposition": f'inline; filename="{path.name}"'})

        def _json(self, status, payload):
            self._send(status, "application/json; charset=utf-8",
                       json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        def _send(self, status, content_type, body, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; "
                             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer((host, port), Handler)
    for record in canvas_runs.recoverable():
        start_canvas_job(record["id"], record["checkpoint"])
    return server


__all__ = ["dump_workflow", "execute_step", "execute_workflow", "load_workflow", "make_server",
           "validate_workflow", "workflow_inputs"]
