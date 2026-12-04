#!/usr/bin/env python3
"""Exercise saved-workflow comparison through the real local HTTP application."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_architecture_lab.workflow_compare.core import _diff, map_shared_input
from workflow_studio import load_workflow, make_server

EXAMPLES = {
    "quick-triage": ROOT / "workflows" / "compare-quick-triage.yaml",
    "review-brief": ROOT / "workflows" / "compare-review-brief.yaml",
}
TICKET = "Urgent: I am locked out after resetting my password."


def request(base_url, method, path, payload=None):
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = Request(base_url + path, data=body, headers=headers, method=method)
    with urlopen(req, timeout=10) as response:
        return response.status, response.headers, response.read()


def json_request(base_url, method, path, payload=None):
    status, headers, body = request(base_url, method, path, payload)
    return status, headers, json.loads(body)


def start_server(project_root):
    server = make_server(project_root, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    for _ in range(100):
        try:
            status, _, body = request(base_url, "GET", "/api/workflows")
            if status == 200:
                return server, thread, base_url
        except (URLError, OSError):
            time.sleep(0.02)
    server.shutdown()
    server.server_close()
    raise RuntimeError("Workflow Studio did not start")


def stop_server(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
    if thread.is_alive():
        raise RuntimeError("Workflow Studio server did not stop")


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    quick = load_workflow(EXAMPLES["quick-triage"])
    review = load_workflow(EXAMPLES["review-brief"])

    # Keep the focused helper checks close to the end-to-end exercise.
    two_inputs = {
        "name": "two input mapping check",
        "model": "offline",
        "parameters": {"ticket": {"type": "string"}, "context": {"type": "string"}},
        "steps": [{"id": "triage", "type": "offline_triage", "ticket": "{{input.ticket}}"}],
    }
    check(map_shared_input(two_inputs, TICKET) == {"ticket": TICKET, "context": TICKET},
          "Shared text should map to every declared workflow input")
    diff = _diff("category: account access", "# Review\ncategory: account access")
    check("--- Workflow A" in diff and "+++ Workflow B" in diff and "+# Review" in diff,
          "Text diff should mark differing output lines")

    with TemporaryDirectory(prefix=".workflow-compare-smoke-", dir=ROOT) as temporary:
        project = Path(temporary)
        server, thread, base_url = start_server(project)
        try:
            status, _, home = request(base_url, "GET", "/")
            check(status == 200 and b'href="/compare">Compare Workflows' in home,
                  "Workflow Studio should link to the comparison page")
            status, _, page = request(base_url, "GET", "/compare")
            check(status == 200 and b'id="left-workflow"' in page and b'id="right-workflow"' in page
                  and b'id="left-preview"' in page and b'id="right-preview"' in page,
                  "Comparison page should expose both selectors and mapped-input previews")
            for saved_name, workflow in (("quick-triage", quick), ("review-brief", review)):
                status, _, result = json_request(base_url, "POST", "/api/workflows", {
                    "name": saved_name,
                    "workflow": workflow,
                })
                check(status == 200 and result["name"] == saved_name,
                      f"Could not save {saved_name}: {result}")

            status, _, names = json_request(base_url, "GET", "/api/workflows")
            check(status == 200 and names == ["quick-triage", "review-brief"],
                  f"Saved workflow selection did not return both examples: {names}")
            for name in names:
                status, _, loaded = json_request(base_url, "GET", f"/api/workflows/{name}")
                check(status == 200, f"Saved workflow {name} could not be loaded")

            status, _, comparison = json_request(base_url, "POST", "/api/workflow-comparisons", {
                "left_name": "quick-triage",
                "right_name": "review-brief",
                "shared_input": TICKET,
            })
            check(status == 201, f"Comparison did not execute: {comparison}")
            comparison_id = comparison["id"]
            left, right = comparison["left"], comparison["right"]
            check(left["mapped_input"] == {"ticket": TICKET}
                  and right["mapped_input"] == {"ticket": TICKET},
                  "Both designs should receive the same mapped ticket")
            check(left["status"] == "finished" and right["status"] == "finished",
                  "Both existing deterministic workflows should finish")
            check(left["final_output"] != right["final_output"],
                  "The two workflow designs should return different final outputs")
            check("account access" in left["final_output"] and "Support review" in right["final_output"],
                  "Expected triage JSON and the review brief in the final outputs")
            check("--- Workflow A" in comparison["diff"] and "+++ Workflow B" in comparison["diff"],
                  "Comparison should include a readable unified output diff")
            check(left["steps"] and right["steps"] and left["duration_ms"] >= 0
                  and right["duration_ms"] >= 0,
                  "Comparison should report executed steps and run durations")
            check("usage" not in left and "usage" not in right,
                  "Do not report usage when the deterministic runner provides none")

            for side in (left, right):
                run_id = side["run_id"]
                check(side["run_url"] == f"/runs/{run_id}", "Run detail URL should use the normal route")
                status, _, record = json_request(base_url, "GET", f"/api/runs/{run_id}")
                check(status == 200 and record["run_id"] == run_id and record["status"] == "finished",
                      f"Missing persisted normal run record: {run_id}")
                check(record["outputs"], f"Run record {run_id} should contain step outputs")
                status, headers, detail = request(base_url, "GET", side["run_url"])
                check(status == 200 and "text/html" in headers["Content-Type"],
                      f"Run detail page failed for {run_id}")
                check(b"Workflow run" in detail and b"account access" in detail,
                      f"Normal run detail should show executed output for {run_id}")

            status, _, saved = json_request(base_url, "POST",
                                             f"/api/workflow-comparisons/{comparison_id}/save",
                                             {"name": "Password access design comparison"})
            check(status == 200 and saved["name"] == "Password access design comparison",
                  "Named comparison was not saved")
            status, _, listed = json_request(base_url, "GET", "/api/workflow-comparisons")
            check(status == 200 and len(listed) == 1 and listed[0]["id"] == comparison_id,
                  "Saved comparison did not appear in the saved comparison list")

            status, headers, markdown = request(
                base_url, "GET", f"/api/workflow-comparisons/{comparison_id}/export.md"
            )
            markdown_text = markdown.decode("utf-8")
            check(status == 200 and "text/markdown" in headers["Content-Type"],
                  "Markdown export route failed")
            check("# Password access design comparison" in markdown_text
                  and left["final_output"] in markdown_text and right["final_output"] in markdown_text,
                  "Markdown export should include its name and both final outputs")
            check(f"[{left['run_id']}]({left['run_url']})" in markdown_text
                  and f"[{right['run_id']}]({right['run_url']})" in markdown_text,
                  "Markdown export should include both normal run links")

            # A fresh application instance against the same project proves disk persistence.
            stop_server(server, thread)
            server = thread = None
            server, thread, base_url = start_server(project)
            status, _, loaded_comparison = json_request(
                base_url, "GET", f"/api/workflow-comparisons/{comparison_id}"
            )
            check(status == 200 and loaded_comparison["name"] == "Password access design comparison"
                  and loaded_comparison["diff"] == comparison["diff"],
                  "Saved comparison did not persist after restarting Workflow Studio")
            status, _, listed_after_restart = json_request(base_url, "GET", "/api/workflow-comparisons")
            check(status == 200 and listed_after_restart[0]["id"] == comparison_id,
                  "Saved comparison list did not persist after restarting Workflow Studio")
            for side in (left, right):
                status, _, record = json_request(base_url, "GET", f"/api/runs/{side['run_id']}")
                check(status == 200 and record["status"] == "finished",
                      "Normal run records did not persist after restarting Workflow Studio")
        finally:
            if server is not None:
                stop_server(server, thread)

    print("Workflow comparison smoke passed: shared mapping, deterministic execution, different outputs, "
          "run records/details, saved comparison persistence, diff, and Markdown export.")


if __name__ == "__main__":
    main()
