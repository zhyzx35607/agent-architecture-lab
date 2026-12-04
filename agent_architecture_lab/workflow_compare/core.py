"""Comparison execution and local persistence for Workflow Studio."""

from __future__ import annotations

import difflib
import json
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

_NAME = re.compile(r"^[^\x00-\x1f\x7f]{1,120}$")
_RUN_ID = re.compile(r"^[a-f0-9]{32}$")


def _now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def map_shared_input(workflow, shared_input):
    """Map the comparison's single text input to every declared workflow input."""
    from workflow_studio import validate_workflow, workflow_inputs

    validate_workflow(workflow)
    if not isinstance(shared_input, str):
        raise TypeError("Shared input must be text")
    return {name: shared_input for name in workflow_inputs(workflow)}


def _run_workflow(root, execute_workflow, workflow, workflow_name, values):
    run_id = uuid4().hex
    started_at = _now()
    start = time.perf_counter()
    step_starts = {}
    events = []
    record = {
        "id": run_id,
        "run_id": run_id,
        "workflow": workflow_name,
        "status": "running",
        "started_at": started_at,
        "finished_at": None,
        "inputs": dict(values),
        "events": events,
        "outputs": {},
        "error": "",
    }

    def on_event(event):
        item = dict(event)
        step = item.get("step")
        if item.get("status") == "running" and step:
            step_starts[step] = time.perf_counter()
        elif item.get("status") in {"complete", "skipped", "error"} and step:
            began = step_starts.pop(step, None)
            if began is not None and "duration_ms" not in item:
                item["duration_ms"] = round((time.perf_counter() - began) * 1000, 2)
        events.append(item)
        if item.get("status") == "complete" and step:
            record["outputs"][step] = item.get("output", "")

    try:
        outputs = execute_workflow(workflow, root, on_event, input_values=values)
        record["outputs"] = outputs
        record["status"] = "finished"
    except Exception as exc:  # preserve a useful run record when a design fails
        record["status"] = "error"
        record["error"] = str(exc).strip() or type(exc).__name__

    duration_ms = round((time.perf_counter() - start) * 1000, 2)
    record["finished_at"] = _now()
    record["duration_ms"] = duration_ms
    steps = [
        {
            "id": event["step"],
            "type": event.get("type", ""),
            "status": event.get("status", ""),
            **({"duration_ms": event["duration_ms"]} if "duration_ms" in event else {}),
        }
        for event in events
        if event.get("status") in {"complete", "skipped", "error"} and event.get("step")
    ]
    usage_values = [event["usage"] for event in events if event.get("usage") is not None]
    usage = usage_values if usage_values else None
    final_output = record["outputs"].get(workflow["steps"][-1]["id"], "")
    view = {
        "workflow": workflow_name,
        "mapped_input": dict(values),
        "run_id": run_id,
        "run_url": f"/runs/{run_id}",
        "api_url": f"/api/runs/{run_id}",
        "status": record["status"],
        "final_output": final_output,
        "steps": steps,
        "duration_ms": duration_ms,
    }
    if usage is not None:
        view["usage"] = usage
    if record["error"]:
        view["error"] = record["error"]
    return view, record


def _text(value):
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _diff(left, right):
    if _text(left) == _text(right):
        return "No output differences.\n"
    left_lines = [line + "\n" for line in _text(left).splitlines()]
    right_lines = [line + "\n" for line in _text(right).splitlines()]
    return "".join(difflib.unified_diff(
        left_lines,
        right_lines,
        fromfile="Workflow A",
        tofile="Workflow B",
    ))


class ComparisonStore:
    """Stores named comparisons and the corresponding executable run records."""

    def __init__(self, project_root, execute_workflow):
        self.project_root = Path(project_root).resolve(strict=True)
        self.root = self.project_root / ".agent-lab" / "workflow_comparisons"
        self.runs = self.root / "runs"
        for directory in (self.project_root / ".agent-lab", self.root, self.runs):
            if directory.is_symlink():
                raise ValueError("Workflow comparison storage cannot use symbolic links")
            directory.mkdir(exist_ok=True)
            directory.resolve(strict=True).relative_to(self.project_root)
        self.execute_workflow = execute_workflow
        self.lock = threading.RLock()

    def compare(self, left_name, left_workflow, right_name, right_workflow, shared_input, name=None):
        """Run both workflows on one text input and persist their comparison and runs."""
        for workflow_name in (left_name, right_name):
            if not isinstance(workflow_name, str) or not workflow_name:
                raise ValueError("Choose two saved workflows")
        if left_name == right_name:
            raise ValueError("Choose two different workflows")
        if name is not None:
            self._validate_name(name)
        from workflow_studio import validate_workflow

        validate_workflow(left_workflow)
        validate_workflow(right_workflow)
        left_input = map_shared_input(left_workflow, shared_input)
        right_input = map_shared_input(right_workflow, shared_input)
        left, left_run = _run_workflow(
            self.project_root, self.execute_workflow, left_workflow, left_name, left_input
        )
        right, right_run = _run_workflow(
            self.project_root, self.execute_workflow, right_workflow, right_name, right_input
        )
        comparison = {
            "id": uuid4().hex,
            "name": name.strip() if name is not None else "",
            "created_at": _now(),
            "saved_at": _now() if name is not None else None,
            "status": "complete" if left["status"] == right["status"] == "finished" else "partial",
            "shared_input": shared_input,
            "left": left,
            "right": right,
            "diff": _diff(left["final_output"], right["final_output"]),
        }
        with self.lock:
            self._write_json(self.runs / f"{left_run['run_id']}.json", left_run)
            self._write_json(self.runs / f"{right_run['run_id']}.json", right_run)
            self._write_json(self.root / f"{comparison['id']}.json", comparison)
        return comparison

    def save(self, comparison_id, name):
        """Give an executed comparison a human-readable saved name."""
        self._validate_name(name)
        with self.lock:
            comparison = self.get(comparison_id)
            if comparison is None:
                return None
            comparison["name"] = name.strip()
            comparison["saved_at"] = _now()
            self._write_json(self.root / f"{comparison_id}.json", comparison)
            return comparison

    def get(self, comparison_id):
        if not isinstance(comparison_id, str) or not _RUN_ID.fullmatch(comparison_id):
            return None
        return self._read_json(self.root / f"{comparison_id}.json")

    def list(self):
        items = []
        for path in self.root.glob("*.json"):
            if path.is_symlink():
                continue
            item = self._read_json(path)
            if item and item.get("saved_at"):
                items.append(item)
        items.sort(key=lambda item: item.get("saved_at", ""), reverse=True)
        return [{key: item[key] for key in ("id", "name", "created_at", "saved_at", "left", "right")}
                for item in items]

    def get_run(self, run_id):
        if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
            return None
        return self._read_json(self.runs / f"{run_id}.json")

    def export_markdown(self, comparison_id):
        comparison = self.get(comparison_id)
        if comparison is None:
            return None
        return export_markdown(comparison)

    @staticmethod
    def _validate_name(name):
        if not isinstance(name, str) or not _NAME.fullmatch(name.strip()):
            raise ValueError("Enter a comparison name up to 120 characters")

    @staticmethod
    def _write_json(path, record):
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)

    @staticmethod
    def _read_json(path):
        if not path.is_file() or path.is_symlink():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


def _fence(text):
    runs = re.findall(r"`+", text)
    marker = "`" * max(3, max((len(run) for run in runs), default=0) + 1)
    return f"{marker}text\n{text}\n{marker}"


def export_markdown(comparison):
    """Render saved outputs, run links, timing, steps, and their text diff."""
    title = comparison.get("name") or "Workflow comparison"
    lines = [f"# {title}", "", f"Input: {_fence(comparison.get('shared_input', ''))}", ""]
    for label, side in (("A", comparison["left"]), ("B", comparison["right"])):
        lines.extend([
            f"## Workflow {label}: {side['workflow']}",
            "",
            f"Run: [{side['run_id']}]({side['run_url']})",
            f"Duration: {side['duration_ms']} ms",
            "",
            "### Final output",
            "",
            _fence(_text(side.get("final_output", ""))),
            "",
            "### Executed steps",
            "",
        ])
        if side.get("steps"):
            lines.extend(f"- `{step['id']}` ({step['type']}) — {step['status']}"
                         + (f", {step['duration_ms']} ms" if "duration_ms" in step else "")
                         for step in side["steps"])
        else:
            lines.append("- No steps completed.")
        if side.get("usage") is not None:
            lines.extend(["", "Usage:", "", _fence(_text(side["usage"]))])
        if side.get("error"):
            lines.extend(["", f"Run error: {side['error']}"])
        lines.append("")
    lines.extend(["## Output diff", "", _fence(comparison.get("diff", "No output differences.")), ""])
    return "\n".join(lines)
