"""HTTP-level coverage for reusable canvas workflow templates."""

import json
import tempfile
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest import TestCase
from urllib.parse import quote

from workflow_studio import make_server


class WorkflowTemplateHttpTests(TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.server = make_server(self.project, port=0)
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
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            headers = {"Content-Type": "application/json"} if body is not None else {}
            connection.request(method, route, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_template_creates_editable_independent_workflow_that_runs(self):
        source_name = "原始工作流"
        template_name = "工单模板"
        renamed_template = "已改名模板"
        copy_name = "模板副本"
        source = {
            "name": source_name,
            "nodes": [{
                "id": "draft", "type": "prompt", "label": "生成摘要",
                "x": 80, "y": 100, "template": "原始内容：{{ticket}}",
            }],
            "edges": [],
        }

        status, body = self.request("POST", "/api/canvas/workflows",
                                    {"name": source_name, "workflow": source})
        self.assertEqual(status, 200, body.decode())
        status, body = self.request("POST", "/api/canvas/templates",
                                    {"name": template_name, "workflow": source})
        self.assertEqual(status, 200, body.decode())
        status, body = self.request("GET", "/api/canvas/templates")
        self.assertEqual(status, 200)
        self.assertIn(template_name, json.loads(body))

        status, body = self.request(
            "POST", f"/api/canvas/templates/{quote(template_name, safe='')}/rename",
            {"newName": renamed_template},
        )
        self.assertEqual(status, 200, body.decode())
        status, body = self.request(
            "POST", f"/api/canvas/templates/{quote(renamed_template, safe='')}/workflows",
            {"name": copy_name},
        )
        self.assertEqual(status, 200, body.decode())
        copy = json.loads(body)["workflow"]
        self.assertEqual(copy, {**source, "name": copy_name})

        copy["nodes"][0]["template"] = "副本已编辑：{{ticket}}"
        status, body = self.request("POST", "/api/canvas/workflows",
                                    {"name": copy_name, "workflow": copy})
        self.assertEqual(status, 200, body.decode())
        status, body = self.request("POST", "/api/canvas/run",
                                    {"workflow": copy, "inputs": {"ticket": "需要跟进"}})
        self.assertEqual(status, 200, body.decode())
        events = [json.loads(line) for line in body.decode().splitlines()]
        completed = next(event for event in events
                         if event.get("step") == "draft" and event["status"] == "complete")
        self.assertEqual(completed["output"], "副本已编辑：需要跟进")
        self.assertEqual(events[-1]["status"], "finished")

        status, body = self.request("GET", f"/api/canvas/workflows/{quote(source_name, safe='')}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), source)
        status, body = self.request(
            "GET", f"/api/canvas/templates/{quote(renamed_template, safe='')}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"name": renamed_template, "workflow": source})
