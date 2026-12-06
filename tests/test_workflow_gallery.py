import json
import tempfile
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest import TestCase

from workflow_studio import make_server, validate_workflow, workflow_inputs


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
            self.assertIn("Launch in editor", html)
            self.assertIn("install(JSON.parse(JSON.stringify(entry.workflow)))", html)
