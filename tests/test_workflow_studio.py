import csv
import json
import subprocess
import sys
import tempfile
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from unittest import TestCase

import yaml

from workflow_studio import dump_workflow, load_workflow, make_server, workflow_inputs

ASYNC_TIMEOUT = 10


class WorkflowFormatTests(TestCase):
    def test_example_yaml_round_trip_keeps_step_order(self):
        example = Path(__file__).parents[1] / "workflow_studio" / "example.yaml"
        workflow = load_workflow(example)

        self.assertEqual(
            [step["type"] for step in workflow["steps"]],
            ["read_file", "prompt_model", "write_markdown"],
        )
        self.assertEqual(yaml.safe_load(dump_workflow(workflow)), workflow)

    def test_empty_parameter_map_infers_template_inputs(self):
        workflow = {
            "name": "CSV example", "parameters": {},
            "steps": [{"id": "triage", "type": "offline_triage", "ticket": "{{input.ticket}}"}],
        }
        self.assertEqual(workflow_inputs(workflow), ["ticket"])


class WorkflowStudioHttpTests(TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.notes = "Shipped the export flow. Add a retry setting next.\n"
        (self.root / "project-notes.md").write_text(self.notes, encoding="utf-8")
        self.server = make_server(self.root, port=0)
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def request(self, method, route, payload=None):
        connection = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            body = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {"Content-Type": "application/json"} if body is not None else {}
            connection.request(method, route, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def test_edit_save_reload_run_and_inspect_markdown(self):
        status, _, page = self.request("GET", "/")
        self.assertEqual(status, 200)
        for control in (b"Workflow Studio", b'id="steps"', b'id="save"', b'id="run"',
                        b"Run with CSV", b"Move step up", b"Step outputs"):
            self.assertIn(control, page)

        status, _, files = self.request("GET", "/api/files")
        self.assertEqual(status, 200)
        self.assertIn("project-notes.md", json.loads(files))

        workflow = {
            "name": "Project briefing",
            "model": "gpt-4o-mini",
            "steps": [
                {"id": "read_notes", "type": "read_file", "path": "project-notes.md"},
                {"id": "write_briefing", "type": "write_markdown", "path": "release-briefing.md",
                 "content": "# Release briefing\n\n{{read_notes}}"},
            ],
        }
        status, _, body = self.request("POST", "/api/workflows", {"name": "release-briefing", "workflow": workflow})
        self.assertEqual(status, 200, body.decode())
        self.assertEqual(json.loads(body), {"name": "release-briefing"})

        status, _, body = self.request("GET", "/api/workflows/release-briefing")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), workflow)

        status, _, body = self.request("POST", "/api/run", {"workflow": workflow})
        self.assertEqual(status, 200)
        events = [json.loads(line) for line in body.decode().splitlines()]
        self.assertEqual(
            [(event.get("step"), event["status"]) for event in events if "step" in event],
            [("read_notes", "running"), ("read_notes", "complete"),
             ("write_briefing", "running"), ("write_briefing", "complete")],
        )
        self.assertEqual(events[-1]["status"], "finished")
        completed = {event["step"]: event for event in events
                     if event.get("status") == "complete" and "step" in event}
        self.assertEqual(completed["read_notes"]["output"], self.notes)
        self.assertIn(self.notes, completed["write_briefing"]["output"])

        status, headers, markdown = self.request("GET", "/api/open?path=release-briefing.md")
        self.assertEqual(status, 200)
        self.assertIn("text/markdown", headers["Content-Type"])
        self.assertEqual(markdown.decode(), "# Release briefing\n\n" + self.notes)

    def test_canvas_load_export_import_and_run_reports_every_node(self):
        status, _, page = self.request("GET", "/canvas")
        self.assertEqual(status, 200)
        self.assertIn("工作流画布".encode(), page)
        self.assertIn("运行详情".encode(), page)
        self.assertIn("修改后批准".encode(), page)
        self.assertIn(b'id="runList"', page)

        status, _, body = self.request("GET", "/api/canvas/example")
        self.assertEqual(status, 200)
        workflow = json.loads(body)
        self.assertEqual({node["type"] for node in workflow["nodes"]},
                         {"prompt", "tool", "router", "reviewer", "output"})

        status, _, body = self.request("POST", "/api/canvas/export", {"workflow": workflow})
        self.assertEqual(status, 200)
        yaml_text = json.loads(body)["yaml"]
        status, _, body = self.request("POST", "/api/canvas/import", {"yaml": yaml_text})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), workflow)

        status, _, body = self.request("POST", "/api/canvas/run", {
            "workflow": workflow,
            "inputs": {"ticket": "The customer cannot sign in after a password reset."},
        })
        self.assertEqual(status, 200)
        events = [json.loads(line) for line in body.decode().splitlines()]
        completed = {event["step"]: event for event in events if event.get("status") == "complete"}
        self.assertEqual(set(completed), {node["id"] for node in workflow["nodes"]})
        self.assertTrue(all(str(event.get("output", "")).strip() for event in completed.values()))
        self.assertTrue(all(isinstance(event.get("duration_ms"), (float, int))
                            for event in completed.values()))
        self.assertEqual(events[-1]["status"], "finished")

    def test_canvas_conditional_application_routes_and_records_comparison(self):
        status, _, page = self.request("GET", "/canvas")
        self.assertEqual(status, 200)
        self.assertIn(b'id="loadConditionalSample"', page)
        self.assertIn("条件出口".encode(), page)
        status, _, body = self.request("GET", "/api/canvas/conditional-branches-example")
        self.assertEqual(status, 200)
        sample = json.loads(body)
        workflow = sample["workflow"]
        condition = next(node for node in workflow["nodes"] if node["type"] == "condition")
        self.assertEqual((condition["field"], condition["operator"], condition["value"]),
                         ("application.amount", "greater_than", 1000))
        status, _, exported = self.request("POST", "/api/canvas/export", {"workflow": workflow})
        self.assertEqual(status, 200)
        status, _, imported = self.request("POST", "/api/canvas/import", {"yaml": json.loads(exported)["yaml"]})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(imported), workflow)

        def start(inputs):
            status, _, result = self.request("POST", "/api/canvas/runs", {"workflow": workflow, "inputs": inputs})
            self.assertEqual(status, 202, result.decode())
            return json.loads(result)["id"]

        def wait_for(run_id, target):
            for _ in range(100):
                status, _, result = self.request("GET", f"/api/canvas/runs/{run_id}")
                self.assertEqual(status, 200)
                record = json.loads(result)
                if record["status"] == target:
                    return record
                if record["status"] == "error":
                    self.fail(record["error"])
                sleep(.02)
            self.fail(f"运行未能到达状态 {target}")

        regular_id = start({"applicant": "林宁", "amount": 800, "purpose": "办公用品"})
        regular = wait_for(regular_id, "complete")
        self.assertEqual(regular["inputs"]["amount"], 800)
        comparison = next(event["comparison"] for event in regular["events"] if "comparison" in event)
        self.assertEqual((comparison["actual"], comparison["matched"], comparison["branch"]),
                         (800, False, "false"))
        self.assertEqual(regular["workflow"]["nodes"][1]["field"], "application.amount")
        self.assertTrue((self.root / "receipts/standard-receipt.txt").is_file())
        self.assertFalse((self.root / "receipts/high-amount-receipt.txt").exists())
        status, _, detail_page = self.request("GET", f"/runs/{regular_id}")
        self.assertEqual(status, 200)
        self.assertIn("判断结果：条件".encode(), detail_page)

        (self.root / "receipts/standard-receipt.txt").unlink()
        high_id = start({"applicant": "王芳", "amount": 2400, "purpose": "设备采购"})
        high = wait_for(high_id, "pending_approval")
        self.assertEqual(high["pending_approval"]["step"], "review_application")
        comparison = next(event["comparison"] for event in high["events"] if "comparison" in event)
        self.assertEqual((comparison["actual"], comparison["matched"], comparison["branch"]),
                         (2400, True, "true"))
        self.assertFalse((self.root / "receipts/standard-receipt.txt").exists())
        self.assertFalse((self.root / "receipts/high-amount-receipt.txt").exists())

        status, _, result = self.request("POST", f"/api/canvas/runs/{high_id}/decision", {"action": "approve"})
        self.assertEqual(status, 202, result.decode())
        high = wait_for(high_id, "complete")
        self.assertTrue((self.root / "receipts/high-amount-receipt.txt").is_file())
        self.assertFalse((self.root / "receipts/standard-receipt.txt").exists())
        status, _, detail_page = self.request("GET", f"/runs/{high_id}")
        self.assertEqual(status, 200)
        self.assertIn("执行路径：条件".encode(), detail_page)

    def test_canvas_approval_survives_restart_and_resumes_or_rejects(self):
        workflow = {
            "name": "人工确认文件",
            "nodes": [
                {"id": "draft", "type": "prompt", "template": "草稿：{{source}}"},
                {"id": "draft_file", "type": "file_write", "path": "draft.txt", "template": "{{draft}}"},
                {"id": "approval", "type": "approval", "instructions": "请检查草稿。",
                 "editable_fields": ["content"]},
                {"id": "final_file", "type": "file_write", "path": "final.txt",
                 "template": "{{approval.content}}"},
            ],
            "edges": [
                {"from": "draft", "to": "draft_file", "input": "input"},
                {"from": "draft", "to": "approval", "input": "content"},
                {"from": "approval", "to": "final_file", "input": "approved"},
            ],
        }

        def create_run(source):
            status, _, body = self.request("POST", "/api/canvas/runs",
                                          {"workflow": workflow, "inputs": {"source": source}})
            self.assertEqual(status, 202, body.decode())
            run_id = json.loads(body)["id"]
            for _ in range(100):
                status, _, body = self.request("GET", f"/api/canvas/runs/{run_id}")
                self.assertEqual(status, 200)
                run = json.loads(body)
                if run["status"] == "pending_approval":
                    return run_id, run
                sleep(.02)
            self.fail("工作流没有进入待人工确认状态")

        run_id, run = create_run("请修改这一段")
        self.assertEqual(run["pending_approval"]["fields"]["content"], "草稿：请修改这一段")
        self.assertEqual((self.root / "draft.txt").read_text(encoding="utf-8"), "草稿：请修改这一段")
        self.assertFalse((self.root / "final.txt").exists())

        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.server = make_server(self.root, port=0)
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        self.thread.start()
        status, _, body = self.request("GET", "/api/canvas/runs")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)[0]["id"], run_id)
        status, _, page = self.request("GET", f"/runs/{run_id}")
        self.assertEqual(status, 200)
        self.assertIn("待审核", page.decode("utf-8"))
        for action in ("批准", "修改后批准", "拒绝执行"):
            self.assertIn(action, page.decode("utf-8"))

        status, _, body = self.request("POST", f"/api/canvas/runs/{run_id}/decision",
                                       {"action": "approve", "fields": {"content": "审核后定稿"}})
        self.assertEqual(status, 202, body.decode())
        for _ in range(100):
            status, _, body = self.request("GET", f"/api/canvas/runs/{run_id}")
            run = json.loads(body)
            if run["status"] == "complete":
                break
            sleep(.02)
        self.assertEqual(run["status"], "complete")
        self.assertEqual((self.root / "final.txt").read_text(encoding="utf-8"), "审核后定稿")

        (self.root / "final.txt").unlink()
        rejected_id, _ = create_run("拒绝这份草稿")
        status, _, body = self.request("POST", f"/api/canvas/runs/{rejected_id}/decision",
                                       {"action": "reject"})
        self.assertEqual(status, 200, body.decode())
        self.assertEqual(json.loads(body)["status"], "rejected")
        self.assertFalse((self.root / "final.txt").exists())

    def test_publish_invoke_poll_and_list_run_history(self):
        workflow = {
            "name": "Published message",
            "parameters": {"message": {"type": "string", "required": True}},
            "steps": [{"id": "write_message", "type": "write_markdown",
                       "path": "published.md", "content": "{{input.message}}"}],
        }
        status, _, body = self.request(
            "POST", "/api/published-workflows",
            {"name": "published-message", "workflowName": "message-workflow", "workflow": workflow},
        )
        self.assertEqual(status, 200, body.decode())
        record = json.loads(body)
        self.assertEqual(record["schema"]["required"], ["message"])

        status, _, body = self.request(
            "POST", "/api/published-workflows/published-message/runs",
            {"inputs": {"message": "Run 42 completed."}},
        )
        self.assertEqual(status, 202)
        run_id = json.loads(body)["run_id"]
        deadline = monotonic() + ASYNC_TIMEOUT
        while monotonic() < deadline:
            status, _, body = self.request("GET", f"/api/runs/{run_id}")
            run = json.loads(body)
            if run["status"] != "running":
                break
            sleep(0.02)
        self.assertEqual(status, 200)
        self.assertEqual(run["status"], "finished")
        self.assertEqual(run["outputs"]["write_message"], "Run 42 completed.")
        self.assertEqual(run["source_workflow"], "message-workflow")

        status, _, body = self.request("GET", "/api/published-workflows/published-message/runs")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)[0]["run_id"], run_id)

    def test_batch_mapping_progress_rerun_details_export_and_cli(self):
        repository = Path(__file__).parents[1]
        workflow = yaml.safe_load((repository / "workflows" / "offline-ticket-triage.yaml").read_text(encoding="utf-8"))
        with (repository / "workflow_studio" / "support-tickets.csv").open(encoding="utf-8", newline="") as stream:
            originals = list(csv.DictReader(stream))

        status, _, body = self.request("POST", "/api/batch", {
            "workflow": workflow, "rows": originals, "mapping": {"ticket": "description"}
        })
        self.assertEqual(status, 202, body.decode())
        batch_id = json.loads(body)["id"]

        def finished_batch():
            deadline = monotonic() + ASYNC_TIMEOUT
            while monotonic() < deadline:
                result, _, payload = self.request("GET", f"/api/batches/{batch_id}")
                self.assertEqual(result, 200)
                batch = json.loads(payload)
                if batch["status"] == "complete":
                    return batch
                sleep(0.02)
            self.fail("Batch did not finish")

        batch = finished_batch()
        rows = batch["rows"]
        self.assertEqual([row["index"] for row in rows], [0, 1, 2])
        self.assertEqual([row["status"] for row in rows], ["complete", "complete", "error"])
        self.assertEqual([row["original"]["ticket_id"] for row in rows], ["T-100", "T-101", "T-102"])
        self.assertEqual(rows[0]["original"]["team"], "accounts")
        self.assertIn('"category": "account access"', rows[0]["outputs"]["triage_ticket"])
        self.assertIn('"category": "billing"', rows[1]["outputs"]["triage_ticket"])
        self.assertEqual(rows[2]["error"], "Ticket text is required")

        run_id = rows[0]["run_id"]
        self.assertEqual(rows[0]["run_url"], f"/runs/{run_id}")
        status, _, page = self.request("GET", rows[0]["run_url"])
        self.assertEqual(status, 200)
        self.assertIn(b"account access", page)

        prior_ids = [row["run_id"] for row in rows]
        status, _, body = self.request("POST", f"/api/batches/{batch_id}/rerun", {"indices": [1]})
        self.assertEqual(status, 202, body.decode())
        rerun = finished_batch()["rows"]
        self.assertEqual(rerun[1]["status"], "complete")
        self.assertNotEqual(rerun[1]["run_id"], prior_ids[1])
        self.assertEqual(rerun[0]["run_id"], prior_ids[0])

        status, headers, body = self.request("GET", f"/api/batches/{batch_id}/export.csv")
        self.assertEqual(status, 200)
        self.assertIn("text/csv", headers["Content-Type"])
        exported = list(csv.DictReader(body.decode().splitlines()))
        self.assertEqual([row["ticket_id"] for row in exported], ["T-100", "T-101", "T-102"])
        self.assertEqual([row["team"] for row in exported], ["accounts", "billing", "platform"])
        self.assertEqual(exported[0]["output_triage_ticket"], rows[0]["outputs"]["triage_ticket"])
        self.assertEqual(exported[2]["error"], "Ticket text is required")

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "cli-results.csv"
            result = subprocess.run([
                sys.executable, "-m", "workflow_studio", "run-csv",
                "--workflow", str(repository / "workflows" / "offline-ticket-triage.yaml"),
                "--csv", str(repository / "workflow_studio" / "support-tickets.csv"),
                "--map", "ticket=description", "--directory", temporary, "--output", str(output),
            ], cwd=repository, capture_output=True, text=True, check=True)
            self.assertIn("成功 2 行，失败 1 行", result.stdout)
            with output.open(encoding="utf-8", newline="") as stream:
                cli_rows = list(csv.DictReader(stream))
            self.assertEqual([row["ticket_id"] for row in cli_rows], ["T-100", "T-101", "T-102"])
            self.assertEqual(cli_rows[2]["error"], "Ticket text is required")
