"""Local storage and execution for workflows exposed as HTTP endpoints."""

from __future__ import annotations

import json
import math
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_PARAMETER = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_INPUT = re.compile(r"\{\{\s*input\.([A-Za-z][A-Za-z0-9_-]*)\s*\}\}")
_TYPES = {"string", "number", "integer", "boolean"}
_MAX_RUNS = 100


def _now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def _json_type(value):
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


def _matches_type(kind, value):
    if kind == "string":
        return isinstance(value, str)
    if kind == "number":
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and (isinstance(value, int) or math.isfinite(value)))
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "boolean":
        return isinstance(value, bool)
    return False


def input_schema(workflow):
    """Build the JSON Schema used by both the invocation form and OpenAPI."""
    parameters = workflow.get("parameters", {})
    if not isinstance(parameters, dict):
        raise TypeError("Workflow parameters must be a mapping")
    properties = {}
    required = []
    for name, definition in parameters.items():
        if not isinstance(name, str) or not _PARAMETER.fullmatch(name):
            raise ValueError("Parameter names must start with a letter and contain only letters, digits, _ or -")
        if not isinstance(definition, dict):
            raise TypeError(f"Parameter {name} must be a mapping")
        kind = definition.get("type", "string")
        if not isinstance(kind, str) or kind not in _TYPES:
            raise ValueError(f"Parameter {name} has an unsupported type")
        is_required = definition.get("required", "default" not in definition)
        if not isinstance(is_required, bool):
            raise TypeError(f"Parameter {name} required must be true or false")
        field = {"type": kind}
        if isinstance(definition.get("description"), str):
            field["description"] = definition["description"]
        if "default" in definition:
            if not _matches_type(kind, definition["default"]):
                raise ValueError(f"Parameter {name} default must be {kind}")
            field["default"] = definition["default"]
        properties[name] = field
        if is_required:
            required.append(name)
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    for step in workflow.get("steps", []):
        for value in step.values():
            if isinstance(value, str):
                for match in _INPUT.finditer(value):
                    if match.group(1) not in properties:
                        raise ValueError(f"Workflow references undeclared input: {match.group(1)}")
    return schema


def validate_inputs(workflow, inputs):
    if not isinstance(inputs, dict):
        raise TypeError("Expected an inputs object")
    schema = input_schema(workflow)
    unknown = set(inputs) - set(schema["properties"])
    if unknown:
        raise ValueError(f"Unknown input: {min(unknown)}")
    values = {}
    for name, definition in workflow.get("parameters", {}).items():
        descriptor = definition
        if name in inputs:
            value = inputs[name]
        elif "default" in descriptor:
            value = descriptor["default"]
        elif descriptor.get("required", True):
            raise ValueError(f"Missing required input: {name}")
        else:
            values[name] = ""
            continue
        kind = descriptor.get("type", "string")
        if not _matches_type(kind, value):
            raise ValueError(f"Input {name} must be {kind}")
        values[name] = _json_type(value)
    return values


class PublishedWorkflowStore:
    """Stores endpoint definitions and recent run records beneath a project."""

    def __init__(self, project_root, execute_workflow):
        project = Path(project_root).resolve(strict=True)
        self.root = project / ".agent-lab" / "published_workflows"
        self.endpoints = self.root / "endpoints"
        self.runs = self.root / "runs"
        for directory in (project / ".agent-lab", self.root, self.endpoints, self.runs):
            if directory.is_symlink():
                raise ValueError("Published workflow storage cannot use symbolic links")
            directory.mkdir(exist_ok=True)
            try:
                directory.resolve(strict=True).relative_to(project)
            except ValueError:
                raise ValueError("Published workflow storage must stay inside the project directory") from None
        self.execute_workflow = execute_workflow
        self.lock = threading.Lock()

    def publish(self, name, workflow, source_workflow=None):
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("Choose an endpoint name using letters, digits, _ or -")
        input_schema(workflow)
        record = {
            "name": name,
            "source_workflow": source_workflow,
            "workflow": workflow,
            "schema": input_schema(workflow),
            "created_at": _now(),
        }
        path = self.endpoints / f"{name}.json"
        self._write_json(path, record)
        return record

    def get(self, name):
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            return None
        path = self.endpoints / f"{name}.json"
        if not path.is_file() or path.is_symlink():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def list(self):
        records = []
        for path in sorted(self.endpoints.glob("*.json")):
            if path.is_symlink():
                continue
            try:
                records.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return records

    def start_run(self, name, inputs):
        endpoint = self.get(name)
        if endpoint is None:
            return None
        values = validate_inputs(endpoint["workflow"], inputs)
        run_id = uuid4().hex
        record = {
            "run_id": run_id,
            "published_workflow": name,
            "source_workflow": endpoint.get("source_workflow"),
            "status": "running",
            "created_at": _now(),
            "finished_at": None,
            "inputs": inputs,
            "events": [],
            "outputs": None,
            "error": None,
        }
        self._save_run(record)
        thread = threading.Thread(target=self._run, args=(record, endpoint, values), daemon=True)
        thread.start()
        return record

    def _run(self, record, endpoint, values):
        def on_event(event):
            record["events"].append(event)
            self._save_run(record)

        try:
            record["outputs"] = self.execute_workflow(
                endpoint["workflow"],
                self.project_root,
                on_event,
                input_values=values,
            )
            record["status"] = "finished"
        except Exception as exc:  # noqa: BLE001 - persist user-visible workflow failures
            record["status"] = "error"
            record["error"] = str(exc)
        record["finished_at"] = _now()
        self._save_run(record)

    @property
    def project_root(self):
        return self.root.parent.parent

    def _save_run(self, record):
        path = self.runs / f"{record['run_id']}.json"
        with self.lock:
            self._write_json(path, record)
            recent = sorted((item for item in self.runs.glob("*.json") if not item.is_symlink()),
                            key=lambda item: item.stat().st_mtime, reverse=True)
            for old in recent[_MAX_RUNS:]:
                old.unlink(missing_ok=True)

    @staticmethod
    def _write_json(path, record):
        temporary = path.with_suffix(f".json.{uuid4().hex}.tmp")
        temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)

    def get_run(self, run_id):
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
            return None
        path = self.runs / f"{run_id}.json"
        with self.lock:
            if not path.is_file() or path.is_symlink():
                return None
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None

    def history(self, name, limit=20):
        records = []
        with self.lock:
            for path in self.runs.glob("*.json"):
                if path.is_symlink():
                    continue
                try:
                    record = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if record.get("published_workflow") == name:
                    records.append(record)
        records.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        return records[:limit]


def openapi_document(record, base_url=""):
    name = record["name"]
    path = f"/api/published-workflows/{name}/runs"
    run_schema = {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "published_workflow": {"type": "string"},
            "source_workflow": {"type": "string", "nullable": True},
            "status": {"type": "string", "enum": ["running", "finished", "error"]},
            "created_at": {"type": "string", "format": "date-time"},
            "finished_at": {"type": "string", "format": "date-time", "nullable": True},
            "inputs": {"type": "object"},
            "events": {"type": "array", "items": {"type": "object"}},
            "outputs": {"type": "object", "nullable": True},
            "error": {"type": "string", "nullable": True},
        },
    }
    return {
        "openapi": "3.0.3",
        "info": {"title": f"{name} workflow", "version": "1.0.0",
                 "description": f"Published workflow from {record.get('source_workflow') or 'an inline workflow'}"},
        "servers": [{"url": base_url or "http://127.0.0.1:8766"}],
        "paths": {
            path: {
                "post": {
                    "summary": f"Run {name}",
                    "operationId": f"run_{name.replace('-', '_')}",
                    "requestBody": {"required": True, "content": {
                        "application/json": {"schema": {
                            "type": "object", "properties": {"inputs": record["schema"]},
                            "required": ["inputs"], "additionalProperties": False,
                        }}
                    }},
                    "responses": {
                        "202": {"description": "Run started", "content": {"application/json": {
                            "schema": {"type": "object", "properties": {
                                "run_id": {"type": "string"}, "status": {"type": "string"},
                                "result_url": {"type": "string"},
                            }}
                        }}},
                        "400": {"description": "Invalid inputs"},
                    },
                },
                "get": {
                    "summary": f"List recent runs for {name}",
                    "parameters": [{"name": "limit", "in": "query", "required": False,
                                    "schema": {"type": "integer", "minimum": 1, "maximum": 100,
                                               "default": 20}}],
                    "responses": {"200": {"description": "Recent runs", "content": {
                        "application/json": {"schema": {"type": "array", "items": run_schema}}
                    }}, "404": {"description": "Published workflow not found"}},
                },
            },
            "/api/runs/{run_id}": {
                "get": {
                    "summary": "Get a run result",
                    "parameters": [{"name": "run_id", "in": "path", "required": True,
                                    "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Workflow run", "content": {
                        "application/json": {"schema": run_schema}
                    }}, "404": {"description": "Run not found"}},
                }
            },
        },
    }


__all__ = ["PublishedWorkflowStore", "input_schema", "openapi_document", "validate_inputs"]
