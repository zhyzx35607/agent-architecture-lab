"""Exercise isolated workflow steps, prior-run reuse, and explicit Apply."""

import copy
import http.client
import json
import os
from queue import Empty, Queue
import shutil
import subprocess
import sys
from threading import Thread
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "workflows" / "step-playground-text.yaml"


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


def _history(url):
    status, body = _request(url, path="/api/full-runs")
    if status != 200:
        raise RuntimeError("Full-run history did not load")
    return json.loads(body)


def _run_workflow(url, workflow, inputs):
    status, body = _request(url, "POST", "/api/run", {"workflow": workflow, "inputs": inputs})
    if status != 200:
        raise RuntimeError("The full workflow did not start")
    events = [json.loads(line) for line in body.splitlines()]
    failure = next((event for event in events if event.get("status") == "error"), None)
    if failure:
        raise RuntimeError(f"The full workflow failed: {failure.get('error', '')}")
    if not events or events[-1].get("status") != "finished":
        raise RuntimeError("The full workflow did not finish")
    return events


def main():
    temp_root = ROOT / ".verify-temp"
    temp_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="step-playground-", dir=temp_root) as temporary:
        project = Path(temporary)
        (project / "workflows").mkdir()
        (project / "workflow_studio").mkdir()
        shutil.copyfile(SAMPLE, project / "workflows" / SAMPLE.name)
        reference_path = project / "workflow_studio" / "support-tickets.csv"
        shutil.copyfile(ROOT / "workflow_studio" / "support-tickets.csv", reference_path)

        name = "step-playground-text"
        inputs = {"ticket": "I cannot sign in to my support portal."}
        server = subprocess.Popen(
            [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(project),
             "--port", "0"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        startup_output = Queue()

        def read_startup_output():
            for line in server.stdout:
                startup_output.put(line)
            startup_output.put(None)

        Thread(target=read_startup_output, daemon=True).start()
        startup_lines = []
        try:
            deadline = monotonic() + 10
            url = None
            while monotonic() < deadline:
                try:
                    line = startup_output.get(timeout=0.1)
                except Empty:
                    if server.poll() is not None:
                        break
                    continue
                if line is None:
                    break
                startup_lines.append(line.rstrip())
                if "http://" in line:
                    url = line[line.index("http://"):].strip()
                    break
            if url is None:
                detail = "\n".join(startup_lines).strip()
                if server.poll() is not None:
                    reason = "Workflow Studio serve command exited before opening the editor"
                else:
                    reason = "Workflow Studio serve command did not announce its editor address"
                raise RuntimeError(f"{reason}: {detail}" if detail else reason)

            for _ in range(100):
                if server.poll() is not None:
                    detail = "\n".join(startup_lines).strip()
                    reason = "Workflow Studio serve command exited before opening the editor"
                    raise RuntimeError(f"{reason}: {detail}" if detail else reason)
                try:
                    status, page = _request(url)
                    break
                except OSError:
                    sleep(0.05)
            else:
                raise RuntimeError("Workflow Studio serve command did not open the editor")
            if status != 200:
                raise RuntimeError("Workflow Studio did not open")
            if ("试运行单个步骤".encode("utf-8") not in page or b'id="apply-step-config"' not in page
                    or b'byId("apply-step-config").onclick = applyStepConfiguration;' not in page):
                raise RuntimeError("Step playground or its explicit Apply action is missing")

            status, body = _request(url, path=f"/api/workflows/{name}")
            if status != 200:
                raise RuntimeError("Saved text-processing workflow did not load")
            workflow = json.loads(body)

            initial_events = _run_workflow(url, workflow, inputs)
            initial_steps = {event["step"]: event for event in initial_events
                             if event.get("status") == "complete" and "step" in event}
            if set(initial_steps) != {step["id"] for step in workflow["steps"]}:
                raise RuntimeError("The sample workflow did not execute every step")
            history = _history(url)
            if len(history) != 1 or history[0]["inputs"] != inputs:
                raise RuntimeError("A genuine full run was not available for input reuse")

            isolated = copy.deepcopy(workflow)
            isolated["steps"][0]["path"] = "missing-upstream.csv"
            output_path = project / "step-playground-output.md"
            output_path.unlink()
            first = _post(url, "/api/step", {
                "workflow": isolated, "stepId": "triage_ticket",
                "inputs": {"ticket": "Please refund the duplicate invoice charge."},
            })
            if first["status"] != "complete" or json.loads(first["output"])["category"] != "billing":
                raise RuntimeError("A custom input did not reach the real isolated middle step")
            if first.get("configuration") != isolated["steps"][1]:
                raise RuntimeError("The step result did not report the exact executed configuration")
            if not isinstance(first.get("elapsedMs"), (int, float)):
                raise RuntimeError("The isolated step did not report elapsed time")
            if output_path.exists():
                raise RuntimeError("The isolated step ran its downstream writer")
            failed = _post(url, "/api/step", {
                "workflow": workflow, "stepId": "triage_ticket", "inputs": {},
            })
            if failed.get("status") != "error" or "ticket" not in failed.get("error", ""):
                raise RuntimeError("The playground did not return the step's actual error")
            if not isinstance(failed.get("elapsedMs"), (int, float)):
                raise RuntimeError("The playground did not report elapsed time")

            history = _history(url)
            if len(history) != 1 or history[0]["inputs"] != inputs:
                raise RuntimeError("Step experiments changed full-run history")
            from_run = copy.deepcopy(workflow)
            from_run["steps"][1]["ticket"] = "{{input.ticket}} {{read_reference}}"
            reused = _post(url, "/api/step", {
                "workflow": from_run,
                "stepId": "triage_ticket",
                "inputs": history[0]["inputs"],
                "outputs": {"read_reference": history[0]["outputs"]["read_reference"]},
            })
            if reused["status"] != "complete" or json.loads(reused["output"])["category"] != "billing":
                raise RuntimeError("A previous full-run input and preceding step output could not be reused")

            applied = copy.deepcopy(workflow)
            applied["steps"][1]["ticket"] = "{{input.ticket}} urgent"
            saved = _post(url, "/api/workflows", {"name": name, "workflow": applied})
            if saved["name"] != name:
                raise RuntimeError("Apply did not save the reviewed workflow configuration")
            status, body = _request(url, path=f"/api/workflows/{name}")
            if status != 200 or json.loads(body) != applied:
                raise RuntimeError("Explicit Apply did not update the saved workflow")
            applied_step = _post(url, "/api/step", {
                "workflow": applied, "stepId": "triage_ticket", "inputs": inputs,
            })
            if (applied_step["status"] != "complete"
                    or json.loads(applied_step["output"])["priority"] != "high"):
                raise RuntimeError("The applied configuration did not affect isolated step execution")
            if _history(url) != history:
                raise RuntimeError("Step experiments or explicit Apply created a full workflow run")
            if output_path.exists():
                raise RuntimeError("The step playground ran its downstream writer")

            final_events = _run_workflow(url, applied, inputs)
            final_steps = {event["step"]: event for event in final_events
                           if event.get("status") == "complete" and "step" in event}
            if set(final_steps) != {step["id"] for step in applied["steps"]}:
                raise RuntimeError("The complete workflow did not execute every step after Apply")
            if json.loads(final_steps["triage_ticket"]["output"])["priority"] != "high":
                raise RuntimeError("The full workflow did not use the applied step configuration")
            if not output_path.is_file() or "high" not in output_path.read_text(encoding="utf-8"):
                raise RuntimeError("The complete workflow did not write its applied result")
            history = _history(url)
            if len(history) != 2 or history[0]["inputs"] != inputs:
                raise RuntimeError("The final complete workflow was not recorded")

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
            if result.get("configuration") != cli_workflow["steps"][1]:
                raise RuntimeError("Single-step CLI did not report the exact executed configuration")
            if not isinstance(result.get("elapsedMs"), (int, float)):
                raise RuntimeError("Single-step CLI did not report elapsed time")
            if (cli_project / "step-playground-output.md").exists():
                raise RuntimeError("The CLI executed the downstream writer")
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
    print("Workflow Studio step playground and agent-lab CLI smoke passed.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        message = f"Step playground smoke failed: {error}"
        if os.environ.get("GITHUB_ACTIONS") == "true":
            annotation = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            print(f"::error title=Step playground smoke failed::{annotation}", flush=True)
        raise SystemExit(message) from None
