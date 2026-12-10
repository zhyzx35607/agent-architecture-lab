"""HTTP smoke coverage for sharing a canvas workflow between projects."""

import json
import tempfile
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest import TestCase
from urllib.parse import quote

import yaml

from workflow_studio import make_server


class WorkflowPortabilityHttpTests(TestCase):
    def setUp(self):
        temporary_root = Path(__file__).resolve().parents[1] / ".tmp"
        temporary_root.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=temporary_root)
        self.addCleanup(temporary.cleanup)
        self.projects = [Path(temporary.name) / name for name in ("source", "target")]
        self.servers = []
        for project in self.projects:
            project.mkdir()
            server = make_server(project, port=0)
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
            thread.start()
            self.servers.append((server, thread))
            self.addCleanup(self.close_server, server, thread)

    @staticmethod
    def close_server(server, thread):
        server.shutdown()
        thread.join()
        server.server_close()

    @staticmethod
    def request(server, method, route, payload=None):
        connection = HTTPConnection(*server.server_address, timeout=5)
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            headers = {"Content-Type": "application/json"} if body is not None else {}
            connection.request(method, route, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def test_export_preview_import_edit_and_run_in_another_project(self):
        source, target = (item[0] for item in self.servers)
        original = {
            "name": "可分享工作流",
            # Keep the canvas order distinct from execution order.
            "nodes": [
                {"id": "summary", "type": "output", "label": "结果", "x": 320, "y": 120,
                 "template": "结果：{{input}}"},
                {"id": "draft", "type": "prompt", "label": "草稿", "x": 80, "y": 120,
                 "template": "原始：{{ticket}}"},
            ],
            "edges": [{"from": "draft", "to": "summary"}],
        }
        status, _, body = self.request(source, "POST", "/api/canvas/workflows",
                                       {"name": original["name"], "workflow": original})
        self.assertEqual(status, 200, body.decode())

        status, headers, exported = self.request(
            source, "GET", f"/api/canvas/workflows/{quote(original['name'], safe='')}/export"
        )
        self.assertEqual(status, 200, exported.decode())
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        portable_workflow = yaml.safe_load(exported)
        self.assertEqual([node["id"] for node in portable_workflow["nodes"]], ["summary", "draft"])
        self.assertEqual(portable_workflow["edges"], original["edges"])

        incomplete = yaml.safe_dump({
            "name": "待补配置",
            "nodes": [{"id": "output", "type": "output"}],
            "edges": [],
        }, allow_unicode=True)
        status, _, body = self.request(target, "POST", "/api/canvas/import", {"yaml": incomplete})
        self.assertEqual(status, 200, body.decode())
        preview = json.loads(body)
        self.assertEqual([step["id"] for step in preview["steps"]], ["output"])
        self.assertEqual(preview["missing_required"], [
            {"node": "output", "field": "template", "label": "输出模板"},
        ])
        self.assertEqual(preview["errors"], [])

        status, _, body = self.request(target, "POST", "/api/canvas/import", {"yaml": exported.decode()})
        self.assertEqual(status, 200, body.decode())
        preview = json.loads(body)
        self.assertEqual([step["id"] for step in preview["steps"]], ["summary", "draft"])
        copy_name = "跨项目副本"
        copy = {**preview["workflow"], "name": copy_name}
        status, _, body = self.request(target, "POST", "/api/canvas/workflows/import",
                                       {"name": copy_name, "workflow": copy})
        self.assertEqual(status, 201, body.decode())
        saved_copy = json.loads(body)["workflow"]
        self.assertEqual(saved_copy["name"], copy_name)
        self.assertEqual([node["id"] for node in saved_copy["nodes"]], ["summary", "draft"])
        self.assertEqual(saved_copy["edges"], original["edges"])

        status, _, body = self.request(target, "POST", "/api/canvas/workflows/import",
                                       {"name": copy_name, "workflow": copy})
        self.assertEqual(status, 409, body.decode())
        saved_copy["nodes"][1]["template"] = "副本：{{ticket}}"
        status, _, body = self.request(target, "POST", "/api/canvas/workflows",
                                       {"name": copy_name, "workflow": saved_copy})
        self.assertEqual(status, 200, body.decode())
        status, _, body = self.request(target, "POST", "/api/canvas/run",
                                       {"workflow": saved_copy, "inputs": {"ticket": "故障"}})
        self.assertEqual(status, 200, body.decode())
        events = [json.loads(line) for line in body.decode().splitlines()]
        result = next(event for event in events
                      if event.get("step") == "summary" and event.get("status") == "complete")
        self.assertEqual(result["output"], "结果：副本：故障")
        self.assertEqual(events[-1]["status"], "finished")

        status, _, body = self.request(source, "GET", f"/api/canvas/workflows/{quote(original['name'], safe='')}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), original)
        status, _, body = self.request(target, "GET", f"/api/canvas/workflows/{quote(copy_name, safe='')}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["nodes"][1]["template"], "副本：{{ticket}}")
