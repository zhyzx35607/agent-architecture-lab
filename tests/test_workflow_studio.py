import csv
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from threading import Barrier, Thread
from time import monotonic, sleep
from urllib.parse import quote
from unittest import TestCase

import yaml

from agent_architecture_lab.human_approval import HumanApprovalRunStore
from workflow_studio import _run_comparison, dump_workflow, load_workflow, make_server, workflow_inputs

ASYNC_TIMEOUT = 10


class HumanApprovalRunStoreTests(TestCase):
    def test_concurrent_saves_keep_atomic_run_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            stores = [HumanApprovalRunStore(temporary) for _ in range(8)]
            start = Barrier(len(stores))

            def save(index):
                start.wait()
                stores[index].save({"id": "a" * 32, "writer": index,
                                    "payload": str(index) + "x" * 65_536})

            with ThreadPoolExecutor(max_workers=len(stores)) as executor:
                futures = [executor.submit(save, index) for index in range(len(stores))]
                for future in futures:
                    future.result()

            saved = json.loads((stores[0].directory / ("a" * 32 + ".json")).read_text(encoding="utf-8"))
            self.assertIn(saved["writer"], range(len(stores)))
            self.assertEqual(len(saved["payload"]), 65_537)
            self.assertFalse(list(stores[0].directory.glob("*.tmp")))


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


class WorkflowRunComparisonTests(TestCase):
    def test_comparison_marks_changed_added_removed_and_unchanged_steps(self):
        first = {
            "id": "first", "workflow": "Ticket flow", "status": "complete",
            "createdAt": "2026-12-11T10:00:00+00:00", "inputs": {"ticket": "old"},
            "outputs": {"keep": "same", "change": "before", "removed": "gone"},
            "duration_ms": 31,
            "events": [
                {"step": "keep", "status": "complete", "input": {"constant": "same"},
                 "output": "same", "duration_ms": 10},
                {"step": "change", "status": "complete", "input": {"ticket": "old"},
                 "output": "before", "duration_ms": 11},
                {"step": "removed", "status": "complete", "input": {},
                 "output": "gone", "duration_ms": 10},
            ],
        }
        second = {
            "id": "second", "workflow": "Ticket flow", "status": "error",
            "createdAt": "2026-12-11T10:01:00+00:00", "inputs": {"ticket": "new"},
            "outputs": {"keep": "same", "change": "after", "added": "new"},
            "duration_ms": 24,
            "events": [
                {"step": "keep", "status": "complete", "input": {"constant": "same"},
                 "output": "same", "duration_ms": 12},
                {"step": "change", "status": "error", "input": {"ticket": "new"},
                 "error": "step failed", "duration_ms": 5},
                {"step": "added", "status": "complete", "input": {},
                 "output": "new", "duration_ms": 7},
            ],
        }

        result = _run_comparison(first, second)

        self.assertEqual([step["change"] for step in result["steps"]],
                         ["same", "changed", "removed", "added"])
        # Duration changes are reported separately from input/output/status changes.
        self.assertEqual(result["steps"][0]["duration_delta_ms"], 2)
        self.assertEqual(result["steps"][0]["first"]["input"], {"constant": "same"})
        self.assertEqual(result["steps"][0]["second"]["output"], "same")
        self.assertEqual(result["steps"][1]["first"]["output"], "before")
        self.assertEqual(result["steps"][1]["second"]["input"], {"ticket": "new"})
        self.assertEqual(result["steps"][1]["second"]["status"], "error")
        self.assertEqual(result["steps"][1]["second"]["error"], "step failed")
        self.assertIsNone(result["steps"][2]["second"])
        self.assertEqual(result["steps"][3]["second"]["output"], "new")
        self.assertEqual(result["first"]["inputs"], {"ticket": "old"})
        self.assertEqual(result["second"]["inputs"], {"ticket": "new"})
        self.assertEqual(result["first"]["duration_ms"], 31)
        self.assertEqual(result["second"]["status"], "error")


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

    def test_workflow_form_presets_follow_current_schema_and_support_crud(self):
        workflow = {
            "name": "参数预设工作流",
            "parameters": {
                "topic": {"type": "string", "required": True},
                "format": {"type": "string", "required": True},
                "api_key": {"type": "string", "required": False},
            },
            "steps": [{"id": "write_briefing", "type": "write_markdown",
                       "path": "briefing.md", "content": "{{input.topic}}"}],
        }
        status, _, body = self.request(
            "POST", "/api/workflows", {"name": "preset-flow", "workflow": workflow},
        )
        self.assertEqual(status, 200, body.decode())

        fields = [
            {"input": "topic", "type": "text", "label": "主题", "description": "主题说明"},
            {"input": "format", "type": "select", "label": "格式", "description": "",
             "options": ["简要", "详细"]},
            {"input": "api_key", "type": "text", "label": "API key", "description": ""},
        ]
        status, _, body = self.request(
            "POST", "/api/workflow-forms/preset-flow", {"fields": fields},
        )
        self.assertEqual(status, 200, body.decode())

        status, _, page = self.request("GET", "/forms/preset-flow")
        self.assertEqual(status, 200)
        for control in ("参数预设".encode(), "选择预设".encode(), "保存预设".encode(),
                        "重命名".encode(), "删除".encode()):
            self.assertIn(control, page)

        preset_route = "/api/workflow-forms/preset-flow/presets"
        status, _, body = self.request("POST", preset_route, {
            "name": "  团队常用  ",
            "values": {"topic": "季度回顾", "format": "详细", "api_key": "secret-value"},
        })
        self.assertEqual(status, 200, body.decode())

        status, _, body = self.request("GET", preset_route)
        self.assertEqual(status, 200, body.decode())
        presets = json.loads(body)
        self.assertEqual(len(presets), 1)
        preset = presets[0]
        self.assertEqual(preset["name"], "团队常用")
        self.assertEqual(preset["values"], {"topic": "季度回顾", "format": "详细"})
        schema = {field["name"]: field for field in preset["schema"]}
        self.assertEqual(schema["topic"]["label"], "主题")
        self.assertEqual(schema["topic"]["type"], "text")
        self.assertTrue(schema["topic"]["required"])
        self.assertEqual(schema["format"]["options"], ["简要", "详细"])
        self.assertFalse(schema["api_key"]["required"])

        encoded_name = quote(preset["name"], safe="")
        status, _, body = self.request(
            "PATCH", f"{preset_route}/{encoded_name}", {"name": "项目常用"},
        )
        self.assertEqual(status, 200, body.decode())
        status, _, body = self.request("GET", preset_route)
        self.assertEqual(status, 200)
        renamed = json.loads(body)
        self.assertEqual(len(renamed), 1)
        self.assertEqual(renamed[0]["id"], preset["id"])
        self.assertEqual(renamed[0]["name"], "项目常用")

        status, _, body = self.request(
            "DELETE", f"{preset_route}/{quote('项目常用', safe='')}",
        )
        self.assertEqual(status, 200, body.decode())
        status, _, body = self.request("GET", preset_route)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), [])

    def test_architecture_comparison_page_displays_separate_local_sample_metrics(self):
        status, _, page = self.request("GET", "/architecture-compare")
        self.assertEqual(status, 200)
        self.assertIn("本地样例实测".encode(), page)
        self.assertIn(b"/api/architecture-sample-run", page)
        self.assertIn("统一口径的成本和延迟指标".encode(), page)
        self.assertIn("未记录不代表零成本或性能相同".encode(), page)
        self.assertIn("与当前选择无关".encode(), page)
        self.assertIn("估算费用".encode(), page)
        self.assertIn("未采集".encode(), page)

        status, _, body = self.request("GET", "/api/architecture-sample-run")
        self.assertEqual(status, 200)
        sample = json.loads(body)
        self.assertEqual(sample["architectures"], [
            "01-stategraph-agent", "02-agent-handoff-runtime",
        ])
        self.assertEqual(sample["results"]["01-stategraph-agent"]["elapsed_ms"], 104.63)
        self.assertEqual(sample["results"]["02-agent-handoff-runtime"]["tool_calls"], 1)
        self.assertTrue(all("estimated_cost" not in result for result in sample["results"].values()))

    def test_edit_save_reload_run_and_inspect_markdown(self):
        status, _, page = self.request("GET", "/")
        self.assertEqual(status, 200)
        for control in ("工作流工作台".encode(), b'id="steps"', b'id="save"', b'id="run"',
                        "使用 CSV 批量运行".encode(), "上移步骤".encode(), "步骤输出".encode()):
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
        self.assertIn(b'id="exportCanvasWorkflow"', page)
        self.assertIn(b'id="importCanvasWorkflow"', page)
        self.assertIn(b'id="exportSelectedCanvasWorkflow"', page)
        self.assertIn(b'id="importSavedCanvasWorkflow"', page)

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
        imported = json.loads(body)["workflow"]
        self.assertEqual(imported, workflow)
        workflow = imported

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

    def test_canvas_run_replay_uses_editable_inputs_and_keeps_separate_results(self):
        workflow = {
            "name": "历史运行重跑",
            "nodes": [{"id": "result", "type": "output",
                       "template": "Greeting: {{name}}; order={{order}}"}],
            "edges": [],
        }
        original_inputs = {"name": "Original Customer", "order": "ORD-1001"}
        status, _, body = self.request("POST", "/api/canvas/runs", {
            "workflow": workflow, "inputs": original_inputs,
        })
        self.assertEqual(status, 202, body.decode())
        source_id = json.loads(body)["id"]

        def completed_run(run_id):
            deadline = monotonic() + ASYNC_TIMEOUT
            while monotonic() < deadline:
                result, _, response = self.request("GET", f"/api/canvas/runs/{run_id}")
                self.assertEqual(result, 200, response.decode())
                run = json.loads(response)
                if run["status"] == "complete":
                    return run
                if run["status"] == "error":
                    self.fail(f"工作流运行失败：{run['error']}")
                sleep(.02)
            self.fail(f"运行 {run_id} 未完成")

        source = completed_run(source_id)
        self.assertEqual(source["inputs"], original_inputs)
        self.assertIn("复制输入并重新运行", self.request("GET", f"/runs/{source_id}")[2].decode())
        replay_inputs = {"name": "Updated Customer", "order": "ORD-2048"}
        status, _, body = self.request(
            "POST", f"/api/canvas/runs/{source_id}/replay", {"inputs": replay_inputs},
        )
        self.assertEqual(status, 202, body.decode())
        replay_id = json.loads(body)["id"]
        self.assertNotEqual(replay_id, source_id)

        replay = completed_run(replay_id)
        self.assertEqual(replay["replayOf"], source_id)
        self.assertEqual(replay["inputs"], replay_inputs)
        self.assertEqual(replay["outputs"]["result"], "Greeting: Updated Customer; order=ORD-2048")
        source_after_replay = json.loads(self.request("GET", f"/api/canvas/runs/{source_id}")[2])
        self.assertEqual(source_after_replay["inputs"], original_inputs)
        self.assertEqual(source_after_replay["outputs"]["result"], "Greeting: Original Customer; order=ORD-1001")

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
        detail_html = page.decode("utf-8")
        self.assertIn("待审核", detail_html)
        for control in ("下载完整运行记录", "复制节点输出", "timeline-node", "/download"):
            self.assertIn(control, detail_html)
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
        self.assertEqual(rows[2]["error"], "必须填写工单内容")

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
        self.assertEqual(exported[2]["error"], "必须填写工单内容")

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
            self.assertEqual(cli_rows[2]["error"], "必须填写工单内容")
