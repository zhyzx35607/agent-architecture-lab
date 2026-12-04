"""Command line actions for local published workflows."""

import argparse
import json
import shlex
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


def _request(base_url, method, path, payload=None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(
        base_url.rstrip("/") + path,
        data=body,
        headers={"Content-Type": "application/json"} if body is not None else {},
        method=method,
    )
    try:
        with urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        try:
            detail = json.loads(error.read().decode("utf-8")).get("error", error.reason)
        except (ValueError, AttributeError):
            detail = error.reason
        raise ValueError(f"Workflow Studio returned HTTP {error.code}: {detail}") from None
    except URLError as error:
        raise ValueError(f"Could not reach Workflow Studio at {base_url}: {error.reason}") from None


def _source_workflow(source, base_url):
    """Load a workflow file or resolve a saved Workflow Studio name."""
    if source.is_file():
        from workflow_studio import load_workflow

        workflow = load_workflow(source)
        try:
            saved = _request(base_url, "GET", "/api/workflows/" + quote(source.stem, safe=""))
        except ValueError:
            saved = None
        source_name = source.stem if saved == workflow else None
        label = source.stem
    else:
        source_name = str(source)
        workflow = _request(base_url, "GET", "/api/workflows/" + quote(source_name, safe=""))
        label = source_name
    return workflow, source_name, label


def _example_inputs(schema):
    examples = {}
    for name, definition in schema.get("properties", {}).items():
        if "default" in definition:
            examples[name] = definition["default"]
        else:
            examples[name] = {"string": "example", "number": 1, "integer": 1,
                              "boolean": False}[definition.get("type", "string")]
    return examples


def _publish(args):
    source = args.file or args.source
    if source is None:
        raise ValueError("Provide a saved workflow name or --file path")
    workflow, source_name, label = _source_workflow(Path(source), args.url)
    record = _request(args.url, "POST", "/api/published-workflows", {
        "name": args.name,
        "workflow": workflow,
        "workflowName": source_name,
    })
    endpoint = record.get("endpoint", f"/api/published-workflows/{quote(args.name, safe='')}/runs")
    print(f"Published {label} as {args.name}")
    body = json.dumps({"inputs": _example_inputs(record.get("schema", {}))}, ensure_ascii=False)
    print(f"Invoke with: curl -X POST {shlex.quote(args.url.rstrip('/') + endpoint)} "
          f"-H 'Content-Type: application/json' -d {shlex.quote(body)}")
    print(f"OpenAPI: {args.url.rstrip('/')}/api/published-workflows/{quote(args.name, safe='')}/openapi.json")


def _try_step(args):
    from workflow_studio import execute_step, load_workflow

    workflow = load_workflow(args.workflow)
    for label, raw in (("--input-json", args.input_json), ("--outputs-json", args.outputs_json)):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ValueError(f"{label} is invalid JSON: {error.msg}") from None
        if not isinstance(value, dict):
            raise ValueError(f"{label} must be a JSON object")
        if label == "--input-json":
            inputs = value
        else:
            outputs = value
    result = execute_step(workflow, args.step, args.directory, inputs, outputs)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "complete" else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="agent-lab", description="Manage local Agent Architecture Lab workflows")
    commands = parser.add_subparsers(dest="command", required=True)
    publish = commands.add_parser("publish", help="publish a workflow as a local HTTP endpoint")
    publish_commands = publish.add_subparsers(dest="publish_command", required=True)
    workflow = publish_commands.add_parser("workflow", help="publish an existing workflow definition")
    workflow.add_argument("source", nargs="?", help="saved workflow name or YAML file path")
    workflow.add_argument("--file", type=Path, help="workflow YAML file")
    workflow.add_argument("--name", required=True, help="name for the published endpoint")
    workflow.add_argument("--url", default="http://127.0.0.1:8766", help="Workflow Studio base URL")
    step = commands.add_parser("try-step", help="execute one workflow step through Workflow Studio")
    step.add_argument("--workflow", type=Path, required=True, help="workflow YAML path")
    step.add_argument("--step", required=True, help="step id to execute")
    step.add_argument("--input-json", default="{}", help="JSON object for {{input.name}} values")
    step.add_argument("--outputs-json", default="{}", help="JSON object for previous step outputs")
    step.add_argument("--directory", type=Path, default=Path.cwd(),
                      help="project directory whose files the step may read or write")
    args = parser.parse_args(argv)
    try:
        if args.command == "publish" and args.publish_command == "workflow":
            if args.file and args.source:
                raise ValueError("Use either a saved workflow name or --file, not both")
            _publish(args)
            return 0
        if args.command == "try-step":
            return _try_step(args)
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"agent-lab: {error}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
