"""Start Workflow Studio and exercise a published workflow through its local API."""

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / "agent_architecture_lab" / "published_workflows" / "examples" / "echo.yaml"


def _free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _curl(url, *, method="GET", payload=None):
    command = ["curl", "--fail-with-body", "--silent", "--show-error"]
    if payload is not None:
        command.extend(("--request", method, "--header", "Content-Type: application/json",
                        "--data-binary", json.dumps(payload, ensure_ascii=False)))
    elif method != "GET":
        command.extend(("--request", method))
    command.append(url)
    result = subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8")
    return result.stdout


def _json(url, *, method="GET", payload=None):
    return json.loads(_curl(url, method=method, payload=payload))


def main():
    if not shutil.which("curl"):
        raise SystemExit("curl is required for this smoke check")
    if not WORKFLOW.is_file():
        raise SystemExit(f"Example workflow is missing: {WORKFLOW.name}")

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PATH"] = f"{ROOT}{os.pathsep}{environment.get('PATH', '')}"

    with TemporaryDirectory(prefix="published-workflow-smoke-") as temporary:
        workspace = Path(temporary)
        workflow_dir = workspace / "workflows"
        workflow_dir.mkdir()
        source_workflow = workflow_dir / WORKFLOW.name
        source_workflow.write_bytes(WORKFLOW.read_bytes())
        server = subprocess.Popen(
            [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(workspace),
             "--port", str(port)],
            cwd=ROOT, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("Workflow Studio exited before becoming ready")
                try:
                    page = _curl(base_url)
                    break
                except (OSError, subprocess.CalledProcessError):
                    sleep(0.1)
            else:
                raise RuntimeError("Workflow Studio did not become ready")
            if 'id="published-detail"' not in page or 'id="invoke-form"' not in page:
                raise RuntimeError("Published workflow controls are missing from the workspace")
            if _json(f"{base_url}/api/workflows/{WORKFLOW.stem}").get("name") != "Published message example":
                raise RuntimeError("Original workflow is not available in the workspace")

            published = subprocess.run(
                [str(ROOT / "agent-lab"), "publish", "workflow", "--file", str(source_workflow),
                 "--name", "echo-example", "--url", base_url],
                cwd=ROOT, env=environment, check=True, capture_output=True, text=True, encoding="utf-8",
            )
            print(published.stdout.strip())

            name = "echo-example"
            detail = _json(f"{base_url}/api/published-workflows/{name}")
            if detail.get("name") != name or "message" not in detail.get("schema", {}).get("properties", {}):
                raise RuntimeError("Published workflow did not expose its message input schema")
            openapi = _json(f"{base_url}/api/published-workflows/{name}/openapi.json")
            if "openapi" not in openapi or not openapi.get("paths"):
                raise RuntimeError("Generated OpenAPI document is empty")

            message = "Build 42 is ready for review."
            started = _json(
                f"{base_url}/api/published-workflows/{name}/runs", method="POST",
                payload={"inputs": {"message": message}},
            )
            run_id = started.get("run_id")
            if not run_id:
                raise RuntimeError("Published workflow did not return a run id")

            for _ in range(100):
                run = _json(f"{base_url}/api/runs/{run_id}")
                if run.get("status") in {"finished", "error"}:
                    break
                sleep(0.1)
            else:
                raise RuntimeError("Published workflow run did not finish")
            output = run.get("outputs", {}).get("write_message")
            expected = f"Published input: {message}"
            if run.get("status") != "finished" or output != expected:
                raise RuntimeError(f"Published workflow returned an unexpected result: {run.get('error') or output}")

            history = _json(f"{base_url}/api/published-workflows/{name}/runs?limit=20")
            recorded = next((entry for entry in history if entry.get("run_id") == run_id), None)
            if not recorded or recorded.get("source_workflow") != WORKFLOW.stem:
                raise RuntimeError("Completed run is missing from the published workflow history")
            output_file = workspace / "published-message.md"
            if not output_file.is_file() or output_file.read_text(encoding="utf-8") != expected:
                raise RuntimeError("Published workflow did not write its expected output file")

            print(f"Run {run_id} finished; result and browser history were verified.")
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Published workflow smoke failed: {error}") from None
