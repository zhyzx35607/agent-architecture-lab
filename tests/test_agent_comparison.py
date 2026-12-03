"""End-to-end checks for configured agent comparisons."""

import json
from http.client import HTTPConnection
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from agent_architecture_lab.agent_comparison.core import run_comparison, write_report
from replay_viewer import make_server

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / ".verify-temp"


class AgentComparisonTests(unittest.TestCase):
    def test_configured_personas_keep_independent_traces_and_exports(self):
        SCRATCH.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="comparison-", dir=SCRATCH) as directory:
            report = run_comparison(
                "Inspect the repository entry points and trace format.",
                ["architecture_mapper", "code_scout"],
                context="Use evidence from files in the checkout.",
                workspace=ROOT,
                output_dir=Path(directory) / "artifacts",
            )
            self.assertEqual(2, len(report["agents"]))
            first, second = report["agents"]
            self.assertEqual("complete", first["status"])
            self.assertEqual("complete", second["status"])
            self.assertNotEqual(first["trace"]["persona"], second["trace"]["persona"])
            self.assertNotEqual(first["trace"]["events"], second["trace"]["events"])
            self.assertTrue(any(event["kind"] == "tool_call" for event in first["events"]))
            self.assertTrue(any(event["kind"] == "tool_call" for event in second["events"]))
            self.assertNotEqual(first["answer"], second["answer"])
            self.assertTrue(first["artifacts"] and second["artifacts"])
            scout_answer = next(agent["answer"] for agent in report["agents"]
                                if agent["name"] == "code_scout")
            self.assertIn("replay_viewer/__init__.py", scout_answer)
            self.assertIn("shared_sdk/trace.py", scout_answer)
            for agent in report["agents"]:
                artifact = agent["artifacts"][0]
                self.assertTrue((Path(directory) / "artifacts" / report["id"]
                                 / agent["name"] / artifact["name"]).is_file())
            json_path, markdown_path = write_report(report, Path(directory) / "reports")
            self.assertTrue(json_path.is_file())
            self.assertTrue(markdown_path.is_file())
            self.assertIn("architecture_mapper", markdown_path.read_text(encoding="utf-8"))
            self.assertIn("code_scout", json_path.read_text(encoding="utf-8"))

    def test_workspace_http_runs_and_persists_a_comparison(self):
        SCRATCH.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="comparison-http-", dir=SCRATCH) as directory:
            traces = Path(directory) / "traces"
            traces.mkdir()
            server = make_server(traces, port=0)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            connection = HTTPConnection(*server.server_address, timeout=15)
            self.addCleanup(connection.close)

            connection.request("GET", "/")
            workspace = connection.getresponse()
            self.assertEqual(200, workspace.status)
            self.assertIn(b"Agent comparison", workspace.read())

            request = json.dumps({
                "task": "Inspect the repository entry points and trace format.",
                "persona_names": ["architecture_mapper", "code_scout"],
                "context": "Use repository evidence.",
                "timeout": 30,
                "max_tool_calls": 10,
            })
            connection.request("POST", "/api/comparison/run", request,
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            self.assertEqual(200, response.status)
            report = json.loads(response.read())
            self.assertEqual(2, len(report["agents"]))
            self.assertNotEqual(report["agents"][0]["trace"]["events"],
                                report["agents"][1]["trace"]["events"])
            saved = traces / "comparisons"
            self.assertTrue((saved / f"{report['id']}.json").is_file())
            self.assertTrue((saved / f"{report['id']}.md").is_file())
            report["winner_note"] = "Prefer the concise implementation survey."
            report["annotations"] = {"code_scout": "Trace details are especially clear."}
            connection.request("POST", "/api/comparison/export/markdown",
                               json.dumps({"report": report}),
                               {"Content-Type": "application/json"})
            markdown_response = connection.getresponse()
            self.assertEqual(200, markdown_response.status)
            markdown = markdown_response.read().decode("utf-8")
            self.assertIn(report["winner_note"], markdown)
            self.assertIn(report["annotations"]["code_scout"], markdown)
            saved_report = json.loads((saved / f"{report['id']}.json").read_text(encoding="utf-8"))
            self.assertEqual(report["winner_note"], saved_report["winner_note"])


if __name__ == "__main__":
    unittest.main()
