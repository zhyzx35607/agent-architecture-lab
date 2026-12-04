"""Exercise the real editor server, isolated runner, run history, and CLI."""

import copy
import http.client
import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "workflows" / "step-playground-text.yaml"


def _port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _request(url, method="GET", path="/", payload=None):
    parsed = urlsplit(url)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    try:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _post(url, path, payload):
    status, body = _request(url, "POST", path, payload)
    result = json.loads(body)
    if status >= 400:
        raise RuntimeError(result.get("error", f"HTTP {status}"))
    return result


def _run(url, workflow, inputs):
    status, body = _request(url, "POST", "/api/run", {"workflow": workflow, "inputs": inputs})
    if status != 200:
        raise RuntimeError("Full workflow run did not start")
    events = [json.loads(line) for line in body.splitlines()]
    error = next((event.get("error") for event in events if event.get("status") == "error"), None)
    if error:
        raise RuntimeError(error)
    if not events or events[-1].get("status") != "finished":
        raise RuntimeError("Full workflow did not finish")
    return events


def main():
    temp_root = ROOT / ".verify-temp"
    temp_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="step-playground-", dir=temp_root) as temporary:
        project = Path(temporary)
        (project / "workflows").mkdir()
        (project / "workflow_studio").mkdir()
        shutil.copyfile(SAMPLE, project / "workflows" / SAMPLE.name)
        shutil.copyfile(ROOT / "workflow_studio" / "support-tickets.csv",
                        project / "workflow_studio" / "support-tickets.csv")
        port = _port()
        url = f"http://127.0.0.1:{port}/"
        server = subprocess.Popen(
            [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(project),
             "--port", str(port)], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("Workflow Studio exited before opening")
                try:
                    status, page = _request(url)
                    if status == 200:
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                raise RuntimeError("Workflow Studio did not open")
            if b"Try one step" not in page:
                raise RuntimeError("Step playground is missing from Workflow Studio")

            name = "step-playground-text"
            status, body = _request(url, path=f"/api/workflows/{name}")
            if status != 200:
                raise RuntimeError("Saved text-processing workflow did not load")
            workflow = json.loads(body)
            inputs = {"ticket": "Please refund the duplicate invoice charge."}

            isolated = copy.deepcopy(workflow)
            isolated["steps"][0]["path"] = "missing-upstream.csv"
            first = _post(url, "/api/step", {
                "workflow": isolated, "stepId": "triage_ticket", "inputs": inputs,
            })
            if first["status"] != "complete" or json.loads(first["output"])["category"] != "billing":
                raise RuntimeError("A custom input did not reach the isolated middle step")
            output_path = project / "step-playground-output.md"
            if output_path.exists():
                raise RuntimeError("The isolated step ran its downstream writer")
            failed = _post(url, "/api/step", {
                "workflow": workflow, "stepId": "triage_ticket", "inputs": {},
            })
            if failed.get("status") != "error" or "ticket" not in failed.get("error", ""):
                raise RuntimeError("The playground did not return the step's actual error")
            if not isinstance(failed.get("elapsedMs"), (int, float)):
                raise RuntimeError("The playground did not report elapsed time")

            _run(url, workflow, inputs)
            status, body = _request(url, path="/api/full-runs")
            history = json.loads(body)
            if status != 200 or len(history) != 1 or history[0]["inputs"] != inputs:
                raise RuntimeError("Full-run input was not available to the playground picker")
            if history[0]["outputs"].get("read_reference") is None:
                raise RuntimeError("Full-run step outputs were not retained")
            from_run = copy.deepcopy(workflow)
            from_run["steps"][1]["ticket"] = "{{read_reference}}"
            reused = _post(url, "/api/step", {
                "workflow": from_run, "stepId": "triage_ticket", "inputs": history[0]["inputs"],
                "outputs": {"read_reference": history[0]["outputs"]["read_reference"]},
            })
            if reused["status"] != "complete" or json.loads(reused["output"])["category"] != "billing":
                raise RuntimeError("A previous full-run step input could not be reused")
            status, body = _request(url, path="/api/full-runs")
            if len(json.loads(body)) != 1:
                raise RuntimeError("An isolated experiment was added to full-run history")

            applied = copy.deepcopy(workflow)
            applied["steps"][1]["ticket"] = "{{input.ticket}} urgent"
            saved = _post(url, "/api/workflows", {"name": name, "workflow": applied})
            if saved["name"] != name:
                raise RuntimeError("Apply did not save the reviewed workflow configuration")
            events = _run(url, applied, inputs)
            results = {event["step"]: event["output"] for event in events if event.get("status") == "complete"}
            if len(results) != 3 or json.loads(results["triage_ticket"])["priority"] != "high":
                raise RuntimeError("The applied configuration did not run through the full workflow")
            if not output_path.is_file() or "high" not in output_path.read_text(encoding="utf-8"):
                raise RuntimeError("The full workflow did not write its downstream result")

            cli_project = project / "cli"
            cli_project.mkdir()
            cli_workflow = copy.deepcopy(applied)
            cli_workflow["steps"][0]["path"] = "missing-upstream.csv"
            cli_path = cli_project / "workflow.yaml"
            cli_path.write_text(yaml.safe_dump(cli_workflow, sort_keys=False), encoding="utf-8")
            cli = subprocess.run(
                [sys.executable, str(ROOT / "agent-lab"), "try-step", "--workflow", str(cli_path),
                 "--step", "triage_ticket", "--input-json", json.dumps(inputs), "--directory", str(cli_project)],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=20,
            )
            if cli.returncode:
                raise RuntimeError(cli.stderr.strip() or "Single-step CLI failed")
            result = json.loads(cli.stdout)
            if result["status"] != "complete" or json.loads(result["output"])["priority"] != "high":
                raise RuntimeError("Single-step CLI did not execute the selected step")
            if (cli_project / "step-playground-output.md").exists():
                raise RuntimeError("The CLI executed the downstream writer")
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    print("Workflow Studio step playground and agent-lab CLI smoke passed.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"Step playground smoke failed: {error}") from None
