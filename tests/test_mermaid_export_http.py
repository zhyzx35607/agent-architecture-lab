"""HTTP regression checks for comparison Mermaid exports."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from agent_architecture_lab.module_map import analyze_modules
from replay_viewer import make_server


class MermaidExportHttpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(
            prefix="mermaid-http-", dir=os.environ.get("TMPDIR")
        )
        self.addCleanup(self.temporary.cleanup)
        traces = Path(self.temporary.name) / "traces"
        traces.mkdir()
        self.server = make_server(traces, port=0)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)
        self.connection = HTTPConnection(*self.server.server_address, timeout=5)
        self.addCleanup(self.connection.close)

    def post_report(self, report):
        self.connection.request(
            "POST",
            "/api/comparison/export/mermaid",
            json.dumps({"report": report}, ensure_ascii=False).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        response = self.connection.getresponse()
        return response, response.read()

    def test_export_route_returns_mermaid_and_persists_comparison(self):
        project = Path(self.temporary.name) / "project"
        package = project / "src" / "app"
        package.mkdir(parents=True)
        (package / "main.py").write_text("from .价格 import PRICE\n", encoding="utf-8")
        (package / "价格.py").write_text("PRICE = 10\n", encoding="utf-8")
        (package / "价格&税.py").write_text("TAX = 2\n", encoding="utf-8")
        report = {
            "id": "mermaid-http-regression",
            "task": "Map local imports",
            "module_map": analyze_modules(project),
            "agents": [],
        }

        response, body = self.post_report(report)

        self.assertEqual(200, response.status)
        self.assertEqual(
            "text/plain; charset=utf-8", response.getheader("Content-Type")
        )
        self.assertEqual(
            "flowchart TD\n"
            '    subgraph module_group_app["app"]\n'
            '        module_0["app.main<br/>src/app/main.py"]\n'
            '        module_1["app.价格<br/>src/app/价格.py"]\n'
            '        module_2["app.价格&amp;税<br/>src/app/价格&amp;税.py"]\n'
            "    end\n"
            "    module_0 --> module_1\n",
            body.decode("utf-8"),
        )
        saved = Path(self.temporary.name) / "traces" / "comparisons"
        saved_report = json.loads(
            (saved / "mermaid-http-regression.json").read_text(encoding="utf-8")
        )
        self.assertEqual(report, saved_report)
        self.assertTrue((saved / "mermaid-http-regression.md").is_file())

    def test_export_route_returns_a_json_error_for_invalid_edges(self):
        report = {
            "id": "invalid-mermaid-http-regression",
            "task": "Map local imports",
            "module_map": {
                "nodes": [{"id": "app.main", "path": "src/app/main.py"}],
                "edges": [{"source": "app.main", "target": "missing", "line": 4}],
            },
        }

        response, body = self.post_report(report)

        self.assertEqual(400, response.status)
        content_type = response.getheader("Content-Type").split(";")[0]
        self.assertEqual("application/json", content_type)
        self.assertIn("unknown node", json.loads(body)["error"])
        saved = Path(self.temporary.name) / "traces" / "comparisons"
        self.assertFalse(saved.exists())


if __name__ == "__main__":
    unittest.main()
