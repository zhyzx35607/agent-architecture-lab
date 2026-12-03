from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
from unittest import TestCase

import yaml

from workflow_studio import dump_workflow, load_workflow, make_server


class WorkflowFormatTests(TestCase):
    def test_example_yaml_round_trip_keeps_step_order(self):
        example = Path(__file__).parents[1] / "workflow_studio" / "example.yaml"
        workflow = load_workflow(example)

        self.assertEqual(
            [step["type"] for step in workflow["steps"]],
            ["read_file", "prompt_model", "write_markdown"],
        )
        self.assertEqual(yaml.safe_load(dump_workflow(workflow)), workflow)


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
                        b"Move step up", b"Step outputs"):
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
        self.assertEqual(events[1]["output"], self.notes)
        self.assertIn(self.notes, events[3]["output"])

        status, headers, markdown = self.request("GET", "/api/open?path=release-briefing.md")
        self.assertEqual(status, 200)
        self.assertIn("text/markdown", headers["Content-Type"])
        self.assertEqual(markdown.decode(), "# Release briefing\n\n" + self.notes)

    def test_canvas_load_export_import_and_run_reports_every_node(self):
        status, _, page = self.request("GET", "/canvas")
        self.assertEqual(status, 200)
        self.assertIn(b"Workflow Canvas", page)
        self.assertIn(b"Run output", page)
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
