"""Launch an offline gallery workflow through the real Workflow Studio server."""

import http.client
import json
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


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


def _free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _run_gallery_workflow(url, project):
    status, page = _request(url)
    if status != 200 or b"Start from a workflow" not in page:
        raise RuntimeError("Workflow Studio editor or gallery did not load")

    status, body = _request(url, path="/api/workflow-gallery")
    if status != 200:
        raise RuntimeError("Workflow gallery did not load")
    gallery = json.loads(body)
    entry = next((item for item in gallery if item.get("id") == "offline-ticket-triage"), None)
    if entry is None:
        raise RuntimeError("Offline ticket-triage example is missing from the gallery")
    if not entry.get("purpose") or not entry.get("preview") or not entry.get("required_inputs"):
        raise RuntimeError("Gallery example is missing its purpose, preview, or required inputs")

    workflow = entry["workflow"]
    inputs = {"ticket": "I cannot sign in after resetting my password."}
    status, body = _request(url, "POST", "/api/run", {"workflow": workflow, "inputs": inputs})
    if status != 200:
        raise RuntimeError("Gallery workflow did not start in Workflow Studio")
    events = [json.loads(line) for line in body.splitlines()]
    failure = next((event for event in events if event.get("status") == "error"), None)
    if failure:
        raise RuntimeError(f"Gallery workflow failed: {failure.get('error', '')}")
    complete = {event["step"]: event for event in events
                if event.get("status") == "complete" and event.get("step")}
    if events[-1].get("status") != "finished" or len(complete) != len(workflow["steps"]):
        raise RuntimeError("Gallery workflow did not complete every step")

    triage_step = next(step for step in workflow["steps"] if step["type"] == "offline_triage")
    triage = json.loads(complete[triage_step["id"]]["output"])
    if triage.get("category") != "account access":
        raise RuntimeError("Gallery workflow did not classify the supplied ticket")
    writer_step = next(step for step in workflow["steps"] if step["type"] == "write_markdown")
    writer = complete[writer_step["id"]]
    output_path = project / writer["file"]
    if not output_path.is_file() or output_path.read_text(encoding="utf-8") != writer["output"]:
        raise RuntimeError("Gallery workflow did not write the inspected Markdown result")
    if "account access" not in writer["output"]:
        raise RuntimeError("Written Markdown does not contain the triage result")


def main():
    with TemporaryDirectory(prefix="workflow-gallery-", dir=ROOT) as temporary:
        project = Path(temporary)
        port = _free_port()
        url = f"http://127.0.0.1:{port}/"
        server = subprocess.Popen(
            [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(project),
             "--port", str(port)],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("Workflow Studio serve command exited before opening the editor")
                try:
                    status, page = _request(url)
                    if status == 200 and b"Workflow Studio" in page:
                        break
                except OSError:
                    pass
                sleep(0.05)
            else:
                raise RuntimeError("Workflow Studio serve command did not open the editor")
            _run_gallery_workflow(url, project)
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
    print("Workflow Studio gallery launch and offline run smoke passed.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"Workflow gallery smoke failed: {error}") from None
