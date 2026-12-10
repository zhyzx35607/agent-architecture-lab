import json
import re
import tempfile
from collections import Counter
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest import TestCase
from urllib.parse import quote

from agent_architecture_lab.workflow_canvas import run_workflow as run_canvas_workflow
from workflow_studio import (
    make_server,
    validate_canvas_workflow,
    validate_workflow,
    workflow_inputs,
)
from agent_architecture_lab.workflow_canvas.store import CanvasWorkflowStore


class WorkflowGalleryTests(TestCase):
    def test_starter_copy_is_saved_editable_and_does_not_change_the_starter(self):
        with tempfile.TemporaryDirectory() as temporary:
            server = make_server(Path(temporary), port=0)
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            connection = HTTPConnection(*server.server_address, timeout=5)
            self.addCleanup(connection.close)

            def request(method, path, payload=None):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
                headers = {"Content-Type": "application/json"} if body is not None else {}
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                raw = response.read()
                return response.status, json.loads(raw) if raw else None

            status, starters = request("GET", "/api/workflow-starters")
            self.assertEqual(status, 200)
            starter = next(item for item in starters if item["id"] == "support-ticket-triage")
            name = "支持工单分类（副本）"
            path = "/api/workflow-starters/support-ticket-triage/workflows"

            status, created = request("POST", path, {"name": name})
            self.assertEqual(status, 201)
            self.assertEqual(created["name"], name)
            self.assertEqual(created["workflow"]["name"], name)
            self.assertNotEqual(created["workflow"], starter["workflow"])

            status, saved = request("GET", f"/api/canvas/workflows/{quote(name, safe='')}")
            self.assertEqual(status, 200)
            self.assertEqual(saved, created["workflow"])

            edited = dict(saved)
            edited["nodes"] = [dict(node) for node in saved["nodes"]]
            edited["nodes"][0]["label"] = "我的工单分类步骤"
            status, result = request("POST", "/api/canvas/workflows", {
                "name": name,
                "workflow": edited,
            })
            self.assertEqual(status, 200)
            self.assertEqual(result["name"], name)
            status, saved = request("GET", f"/api/canvas/workflows/{quote(name, safe='')}")
            self.assertEqual(status, 200)
            self.assertEqual(saved["nodes"][0]["label"], "我的工单分类步骤")

            status, starters_after_edit = request("GET", "/api/workflow-starters")
            self.assertEqual(status, 200)
            original_after_edit = next(item for item in starters_after_edit
                                       if item["id"] == starter["id"])
            self.assertEqual(original_after_edit["workflow"], starter["workflow"])

            duplicate_status, _ = request("POST", path, {"name": name})
            self.assertEqual(duplicate_status, 400)
            unknown_status, _ = request("POST", "/api/workflow-starters/unknown/workflows", {
                "name": "未知示例副本",
            })
            self.assertEqual(unknown_status, 404)

    def test_gallery_previews_launchable_workflows_in_the_editor(self):
        with tempfile.TemporaryDirectory() as temporary:
            server = make_server(Path(temporary), port=0)
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            connection = HTTPConnection(*server.server_address, timeout=5)
            self.addCleanup(connection.close)

            connection.request("GET", "/api/workflow-gallery")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            entries = json.loads(response.read())

            self.assertGreaterEqual(len(entries), 3)
            self.assertTrue(all(entry["purpose"] and entry["preview"] for entry in entries))
            types = set()
            for entry in entries:
                workflow = entry["workflow"]
                validate_workflow(workflow)
                self.assertEqual(entry["required_inputs"], workflow_inputs(workflow))
                types.update(step["type"] for step in workflow["steps"])
            self.assertTrue({"offline_triage", "read_file", "prompt_model", "write_markdown"} <= types)

            connection.request("GET", "/")
            page = connection.getresponse()
            self.assertEqual(page.status, 200)
            html = page.read().decode("utf-8")
            self.assertIn('id="gallery-cards"', html)
            self.assertIn("在工作台中打开副本", html)
            self.assertIn("install(JSON.parse(JSON.stringify(entry.workflow)))", html)

            connection.request("GET", "/canvas")
            page = connection.getresponse()
            self.assertEqual(page.status, 200)
            canvas_html = page.read().decode("utf-8")
            static_html = re.sub(r"<script\b[^>]*>.*?</script>", "", canvas_html,
                                 flags=re.IGNORECASE | re.DOTALL)
            tag_ids = [identifier for tag in re.findall(r"<[^>]+>", static_html)
                       for identifier in re.findall(r'(?<![\w-])id="([^"]+)"', tag)]
            duplicate_ids = [identifier for identifier, count in Counter(
                tag_ids
            ).items() if count > 1]
            self.assertEqual(duplicate_ids, [])

            connection.request("GET", "/api/workflow-starters")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            starters = json.loads(response.read())
            self.assertEqual(
                {starter["id"] for starter in starters},
                {
                    "support-ticket-triage",
                    "expense-request-review",
                    "customer-reply-draft",
                    "batch-ticket-triage",
                },
            )
            expected_outputs = {
                "support-ticket-triage": ("handoff_summary", ("技术支持", "高")),
                "expense-request-review": ("detailed_review", ("1280", "负责人复核")),
                "customer-reply-draft": ("reply_draft", ("周宁", "登录后页面一直显示加载中")),
                "batch-ticket-triage": ("classify_tickets", ("technical", "billing", "account")),
            }
            for starter in starters:
                validate_canvas_workflow(starter["workflow"])
                self.assertTrue(starter["purpose"] and starter["preview"])
                self.assertTrue(starter["required_inputs"])
                self.assertTrue(starter["input_examples"])
                outputs = run_canvas_workflow(starter["workflow"], starter["input_examples"])
                output_node, expected_text = expected_outputs[starter["id"]]
                result = json.dumps(outputs[output_node], ensure_ascii=False)
                self.assertTrue(all(text in result for text in expected_text), starter["id"])

            store = CanvasWorkflowStore(Path(temporary))
            copy_name = "批量工单分类（副本）"
            workflow_copy = {**starters[-1]["workflow"], "name": copy_name}
            store.save(copy_name, workflow_copy)
            self.assertEqual(store.load(copy_name)["name"], copy_name)

            connection.request("GET", "/api/canvas/starters")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            legacy_starters = json.loads(response.read())
            self.assertEqual({item["id"] for item in legacy_starters}, {item["id"] for item in starters})
            self.assertTrue(all(item["description"] and item["inputs"] for item in legacy_starters))
