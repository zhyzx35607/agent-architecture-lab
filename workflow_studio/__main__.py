"""Start the Workflow Studio editor."""

import argparse
import csv
import json
from pathlib import Path

from workflow_studio import (
    _batch_export,
    _row_inputs,
    execute_step,
    execute_workflow,
    load_workflow,
    make_server,
    workflow_inputs,
)


def run_csv(workflow_path, csv_path, output_path, directory, mappings):
    workflow = load_workflow(workflow_path)
    with Path(csv_path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError("CSV needs unique column headers")
        originals = list(reader)
    if not originals:
        raise ValueError("CSV needs at least one data row")

    mapping = {}
    for value in mappings:
        if "=" not in value:
            raise ValueError("Use --map workflow_input=csv_column")
        name, column = value.split("=", 1)
        if name in mapping:
            raise ValueError(f"Workflow input is mapped more than once: {name}")
        mapping[name] = column
    if not mappings:
        mapping = {name: name for name in workflow_inputs(workflow)
                   if all(name in row for row in originals)}
    rows = []
    for index, original in enumerate(originals):
        if None in original:
            raise ValueError(f"CSV row {index + 2} has more values than its header")
        original = {key: "" if value is None else value for key, value in original.items()}
        row = {"index": index, "status": "running", "original": original, "outputs": {}, "error": ""}
        try:
            inputs = _row_inputs(workflow, original, mapping)
            row["outputs"] = execute_workflow(workflow, directory, input_values=inputs)
            row["status"] = "complete"
        except Exception as exc:
            row["status"] = "error"
            row["error"] = (str(exc).strip() or type(exc).__name__)[:240]
        rows.append(row)
    batch = {"rows": rows}
    Path(output_path).write_bytes(_batch_export(batch, workflow))
    complete = sum(row["status"] == "complete" for row in rows)
    failed = len(rows) - complete
    print(f"Batch finished: {complete} complete, {failed} failed; exported {output_path}")


def run_step(workflow_path, step_id, input_json, outputs_json, directory):
    workflow = load_workflow(workflow_path)
    try:
        inputs = json.loads(input_json)
    except json.JSONDecodeError as error:
        raise ValueError(f"--input-json is invalid JSON: {error.msg}") from None
    if not isinstance(inputs, dict):
        raise ValueError("--input-json must be a JSON object")
    try:
        outputs = json.loads(outputs_json)
    except json.JSONDecodeError as error:
        raise ValueError(f"--outputs-json is invalid JSON: {error.msg}") from None
    if not isinstance(outputs, dict):
        raise ValueError("--outputs-json must be a JSON object")
    result = execute_step(workflow, step_id, directory, inputs, outputs)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "complete" else 1


def main():
    parser = argparse.ArgumentParser(description="Run local Workflow Studio workflows")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="open the visual workflow editor")
    serve.add_argument("--directory", type=Path, default=Path.cwd(),
                       help="project directory whose files workflows may read or write")
    serve.add_argument("--port", type=int, default=8766)
    batch = commands.add_parser("run-csv", help="run a saved workflow for each CSV row")
    batch.add_argument("--workflow", type=Path, required=True, help="saved workflow YAML path")
    batch.add_argument("--csv", type=Path, required=True, help="input CSV path")
    batch.add_argument("--map", action="append", default=[], metavar="INPUT=COLUMN",
                       help="map a workflow input name to a CSV column; repeat as needed")
    batch.add_argument("--directory", type=Path, default=Path.cwd(),
                       help="project directory workflow steps may read or write")
    batch.add_argument("--output", type=Path, default=Path("batch-results.csv"),
                       help="CSV destination (default: batch-results.csv)")
    step = commands.add_parser("try-step", help="execute exactly one step from a workflow")
    step.add_argument("--workflow", type=Path, required=True, help="workflow YAML path")
    step.add_argument("--step", required=True, help="step id to execute")
    step.add_argument("--input-json", default="{}", help="JSON object for {{input.name}} values")
    step.add_argument("--outputs-json", default="{}", help="JSON object for previous step outputs")
    step.add_argument("--directory", type=Path, default=Path.cwd(),
                      help="project directory whose files the step may read or write")
    args = parser.parse_args()
    try:
        if args.command == "run-csv":
            run_csv(args.workflow, args.csv, args.output, args.directory, args.map)
        elif args.command == "try-step":
            return run_step(args.workflow, args.step, args.input_json, args.outputs_json, args.directory)
        else:
            with make_server(args.directory, args.port) as server:
                host, port = server.server_address
                print(f"Workflow Studio at http://{host}:{port}/", flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
    except (OSError, ValueError, TypeError) as error:
        parser.exit(1, f"workflow-studio: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
