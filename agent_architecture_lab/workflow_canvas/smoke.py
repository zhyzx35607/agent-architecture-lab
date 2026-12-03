"""Exercise Workflow Studio's canvas route and the offline support-triage run."""

import json
from http.client import HTTPConnection
from pathlib import Path
import socket
import subprocess
import sys
from time import sleep
from urllib.parse import urlsplit

_ROOT = Path(__file__).resolve().parents[2]


def _request(url, method="GET", path="/", payload=None):
    parsed = urlsplit(url)
    connection = HTTPConnection(parsed.hostname, parsed.port, timeout=10)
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


def main():
    port = _free_port()
    url = f"http://127.0.0.1:{port}/"
    process = subprocess.Popen(
        [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(_ROOT), "--port", str(port)],
        cwd=_ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise SystemExit("Workflow Studio serve command exited before opening the canvas")
            try:
                status, page = _request(url)
                if status == 200:
                    break
            except OSError:
                pass
            sleep(.05)
        else:
            raise SystemExit("Workflow Studio serve command did not open")
        if b'href="/canvas"' not in page:
            raise SystemExit("Workflow Studio does not link to the canvas")

        status, page = _request(url, "GET", "/canvas")
        if status != 200 or b"Workflow Canvas" not in page or b"Run output" not in page:
            raise SystemExit("Canvas page or visible output panel failed to load")

        status, body = _request(url, "GET", "/api/canvas/example")
        if status != 200:
            raise SystemExit("Support-triage sample failed to load")
        workflow = json.loads(body)
        status, body = _request(url, "POST", "/api/canvas/run", {
            "workflow": workflow,
            "inputs": {"ticket": "The customer cannot sign in after resetting their password."},
        })
        if status != 200:
            raise SystemExit("Support-triage sample failed to start")
        events = [json.loads(line) for line in body.decode("utf-8").splitlines()]
        completed = {event["step"]: event for event in events if event.get("status") == "complete"}
        expected = {node["id"] for node in workflow["nodes"]}
        if (events[-1].get("status") != "finished" or set(completed) != expected
                or any(not str(event.get("output", "")).strip() for event in completed.values())):
            raise SystemExit("Canvas run did not produce a visible output for every configured node")
        print(f"Canvas-to-run smoke passed: {len(completed)} nodes produced outputs in Workflow Studio.")
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


if __name__ == "__main__":
    main()
