import json
import re
import tempfile
from collections import Counter
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest import TestCase

from agent_architecture_lab.workflow_canvas import run_workflow as run_canvas_workflow
from workflow_studio import (
    make_server,
    validate_canvas_workflow,
    validate_workflow,
    workflow_inputs,
)
from agent_architecture_lab.workflow_canvas.store import CanvasWorkflowStore


class WorkflowGalleryTests(TestCase):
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
