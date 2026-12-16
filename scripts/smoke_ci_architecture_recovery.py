"""通过真实首页模板入口验证离线画布运行和重启后的结果恢复。"""

import json
from http.client import HTTPConnection
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from time import monotonic, sleep
from urllib.parse import quote


ROOT = Path(__file__).resolve().parents[1]
STARTER_ID = "support-ticket-triage"
WORKFLOW_NAME = "ci-offline-recovery-copy"
EXPECTED_CATEGORY = "technical"
EXPECTED_PRIORITY = "high"


def _request(port, method="GET", path="/", payload=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _json_response(port, method="GET", path="/", payload=None, expected_status=200):
    status, body = _request(port, method, path, payload)
    if status != expected_status:
        detail = body.decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} returned HTTP {status}: {detail}")
    try:
        return json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError(f"{method} {path} returned invalid JSON") from error


def _free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _stop_server(process):
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _start_server(directory, port, timeout=10):
    process = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "workflow_studio", "serve",
         "--directory", str(directory), "--port", str(port)],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    try:
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            if process.poll() is not None:
                stderr = process.communicate()[1].decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"Workflow Studio exited during startup: {stderr}")
            try:
                status, page = _request(port)
                if status == 200 and "<title>工作流工作台</title>".encode() in page:
                    return process
            except OSError:
                pass
            sleep(0.05)
        raise RuntimeError(f"Workflow Studio homepage did not start within {timeout:g} seconds")
    except Exception:
        _stop_server(process)
        raise


def _create_workflow_from_homepage(port):
    status, homepage = _request(port)
    if status != 200 or b"/canvas#starters" not in homepage:
        raise RuntimeError("Workflow Studio homepage does not link to the canvas starter gallery")

    status, canvas = _request(port, path="/canvas")
    if status != 200 or any(control not in canvas for control in
                            (b'id="openStarters"', b'id="starterPreview"', b'id="createStarter"')):
        raise RuntimeError("Workflow canvas is missing starter browsing and creation controls")

    starters = _json_response(port, path="/api/workflow-starters")
    starter = next((item for item in starters if item.get("id") == STARTER_ID), None)
    if starter is None or not starter.get("input_examples"):
        raise RuntimeError("The offline support-ticket starter is missing its example input")

    route = f"/api/workflow-starters/{quote(STARTER_ID, safe='')}/workflows"
    created = _json_response(
        port, "POST", route, {"name": WORKFLOW_NAME}, expected_status=201,
    )
    workflow = created.get("workflow")
    if created.get("name") != WORKFLOW_NAME or not isinstance(workflow, dict):
        raise RuntimeError("Starter endpoint did not create a named canvas workflow")
    if workflow.get("nodes") != starter["workflow"].get("nodes"):
        raise RuntimeError("Created workflow does not preserve the selected starter nodes")

    saved_names = _json_response(port, path="/api/canvas/workflows")
    if WORKFLOW_NAME not in saved_names:
        raise RuntimeError("The starter copy is missing from the saved canvas workflows")
    saved = _json_response(port, path=f"/api/canvas/workflows/{quote(WORKFLOW_NAME, safe='')}")
    if saved != workflow:
        raise RuntimeError("The saved starter copy cannot be read back")
    return workflow, starter["input_examples"]


def _run_workflow(port, workflow, inputs):
    started = _json_response(
        port, "POST", "/api/canvas/runs", {"workflow": workflow, "inputs": inputs},
        expected_status=202,
    )
    run_id = started.get("run_id")
    if not run_id:
        raise RuntimeError("Canvas run endpoint did not return a run id")

    deadline = monotonic() + 15
    while monotonic() < deadline:
        run = _json_response(port, path=f"/api/canvas/runs/{run_id}")
        if run.get("status") not in {"queued", "running"}:
            break
        sleep(0.05)
    else:
        raise RuntimeError("Offline canvas workflow did not finish within 15 seconds")

    if run.get("status") != "complete":
        raise RuntimeError(f"Offline canvas workflow failed: {run.get('error') or run.get('status')}")
    outputs = run.get("outputs", {})
    triage = outputs.get("classify_ticket", {})
    if triage.get("category") != EXPECTED_CATEGORY or triage.get("priority") != EXPECTED_PRIORITY:
        raise RuntimeError(f"Unexpected offline ticket classification: {triage}")
    summary = outputs.get("handoff_summary", "")
    if not all(text in summary for text in ("技术支持", "高", "登录后台")):
        raise RuntimeError(f"Offline workflow returned an unexpected result summary: {summary}")
    if run.get("workflow") != workflow or run.get("inputs") != inputs:
        raise RuntimeError("Run record does not preserve the selected workflow and example inputs")
    return run_id, run


def _verify_saved_result(port, run_id, expected_run):
    recovered = _json_response(port, path=f"/api/canvas/runs/{run_id}")
    if recovered != expected_run:
        raise RuntimeError("Restarted Workflow Studio did not restore the completed run result")
    history = _json_response(port, path="/api/canvas/runs")
    if not any(run.get("id") == run_id for run in history):
        raise RuntimeError("Restarted Workflow Studio is missing the run from canvas history")
    detail_url = recovered.get("detail_url")
    if not detail_url:
        raise RuntimeError("Recovered run does not provide a result detail page")
    status, page = _request(port, path=detail_url)
    if status != 200 or "工作流运行详情".encode() not in page or run_id.encode() not in page:
        raise RuntimeError("Recovered run result detail page could not be opened")


def main():
    with TemporaryDirectory(prefix="ci-architecture-recovery-", dir=gettempdir()) as temporary:
        project = Path(temporary)
        port = _free_port()
        process = _start_server(project, port)
        try:
            workflow, inputs = _create_workflow_from_homepage(port)
            run_id, run = _run_workflow(port, workflow, inputs)
        finally:
            _stop_server(process)

        process = _start_server(project, port)
        try:
            _verify_saved_result(port, run_id, run)
        finally:
            _stop_server(process)
    print("CI architecture recovery smoke passed: homepage, offline canvas run, and restart result recovery.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as error:
        print(f"CI architecture recovery smoke failed: {error}", file=sys.stderr)
        raise SystemExit(1)
