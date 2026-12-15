"""HTTP integration tests for persistent architecture decision records."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from architecture_backend.comparison import compare_architectures
from workflow_studio import make_server


FIRST_ARCHITECTURE = "01-stategraph-agent"
SECOND_ARCHITECTURE = "02-agent-handoff-runtime"


class ArchitectureDecisionHttpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(
            prefix="architecture-decisions-http-", dir=os.environ.get("TMPDIR")
        )
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name) / "project"
        self.project.mkdir()
        self.server = None
        self.thread = None
        self.addCleanup(self.stop_server)
        self.start_server()

    def start_server(self):
        self.server = make_server(self.project, port=0)
        self.thread = Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": .01},
            daemon=True,
        )
        self.thread.start()

    def stop_server(self):
        if self.server is None:
            return
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.server = None
        self.thread = None

    def request(self, method, route, payload=None):
        connection = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            body = (
                json.dumps(payload, ensure_ascii=False).encode("utf-8")
                if payload is not None
                else None
            )
            headers = {"Content-Type": "application/json"} if body is not None else {}
            connection.request(method, route, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    @staticmethod
    def decision_payload():
        return {
            "first": FIRST_ARCHITECTURE,
            "second": SECOND_ARCHITECTURE,
            "selected": SECOND_ARCHITECTURE,
            "dimensions": ["components", "memory"],
            "conclusion": "采用交接运行时，满足本次任务的可靠移交需求。",
            "rationale": "本项目优先考虑明确的交接边界与状态恢复能力。",
        }

    def test_create_read_export_and_keep_decision_after_server_restart(self):
        payload = self.decision_payload()
        status, _, body = self.request(
            "POST", "/api/architecture-decisions", payload
        )

        self.assertEqual(201, status, body.decode("utf-8"))
        decision = json.loads(body)["decision"]
        comparison = compare_architectures(payload["first"], payload["second"])
        expected_dimensions = [
            row
            for row in comparison["differences"]
            if row["key"] in payload["dimensions"]
        ]
        self.assertEqual(comparison["first"], decision["first"])
        self.assertEqual(comparison["second"], decision["second"])
        self.assertEqual(payload["selected"], decision["selected_id"])
        self.assertEqual(expected_dimensions, decision["dimensions"])
        self.assertEqual(payload["conclusion"], decision["conclusion"])
        self.assertEqual(payload["rationale"], decision["rationale"])

        status, _, body = self.request("GET", "/api/architecture-decisions")
        self.assertEqual(200, status, body.decode("utf-8"))
        self.assertEqual([decision], json.loads(body)["decisions"])

        status, _, body = self.request(
            "GET", f"/api/architecture-decisions/{decision['id']}"
        )
        self.assertEqual(200, status, body.decode("utf-8"))
        self.assertEqual(decision, json.loads(body)["decision"])

        status, _, body = self.request(
            "GET", f"/architecture-decisions/{decision['id']}"
        )
        page = body.decode("utf-8")
        self.assertEqual(200, status, page)
        self.assertIn('download.textContent = "下载 Markdown 记录";', page)
        self.assertIn(
            'download.href = `/api/architecture-decisions/${encodeURIComponent(String(id))}/markdown`;',
            page,
        )

        status, headers, body = self.request(
            "GET", f"/api/architecture-decisions/{decision['id']}/markdown"
        )
        markdown = body.decode("utf-8")
        self.assertEqual(200, status, markdown)
        self.assertEqual("text/markdown; charset=utf-8", headers["Content-Type"])
        self.assertEqual(
            f'attachment; filename="architecture-decision-{decision["id"]}.md"',
            headers["Content-Disposition"],
        )
        self.assertIn(
            f"- 方案一：{decision['first']['name']}（`{decision['first']['id']}`）",
            markdown,
        )
        self.assertIn(
            f"- 方案二：{decision['second']['name']}（`{decision['second']['id']}`）",
            markdown,
        )
        selected = decision["second"]
        self.assertIn(
            f"- 所选方案：{selected['name']}（`{selected['id']}`）",
            markdown,
        )
        self.assertIn(f"- 日期：{decision['created_at']}", markdown)
        self.assertIn("## 维度比较", markdown)
        for dimension in decision["dimensions"]:
            self.assertIn(f"### {dimension['label']}", markdown)
            for value in dimension["first"] + dimension["second"]:
                self.assertIn(value, markdown)
        self.assertIn(payload["conclusion"], markdown)
        self.assertIn(payload["rationale"], markdown)

        self.stop_server()
        self.start_server()
        status, _, body = self.request(
            "GET", f"/api/architecture-decisions/{decision['id']}"
        )
        self.assertEqual(200, status, body.decode("utf-8"))
        self.assertEqual(decision, json.loads(body)["decision"])

        status, _, body = self.request("GET", "/api/architecture-decisions")
        self.assertEqual(200, status, body.decode("utf-8"))
        self.assertEqual([decision], json.loads(body)["decisions"])

    def test_markdown_export_rejects_invalid_decision_id(self):
        status, _, body = self.request(
            "GET", "/api/architecture-decisions/not-a-decision-id/markdown"
        )

        self.assertEqual(400, status, body.decode("utf-8"))

    def test_markdown_export_returns_404_for_unknown_decision(self):
        status, _, body = self.request(
            "GET",
            "/api/architecture-decisions/00000000000000000000000000000000/markdown",
        )

        self.assertEqual(404, status, body.decode("utf-8"))

    def test_create_rejects_invalid_selection_dimension_and_missing_field(self):
        payload = self.decision_payload()
        invalid_selection = {**payload, "selected": "03-browser-research-agent"}
        invalid_dimension = {**payload, "dimensions": ["not-a-comparison-dimension"]}
        missing_field = {key: value for key, value in payload.items() if key != "conclusion"}

        for invalid_payload in (invalid_selection, invalid_dimension, missing_field):
            with self.subTest(payload=invalid_payload):
                status, _, body = self.request(
                    "POST", "/api/architecture-decisions", invalid_payload
                )
                self.assertEqual(400, status, body.decode("utf-8"))

    def test_create_accepts_missing_optional_rationale(self):
        payload = self.decision_payload()
        payload.pop("rationale")

        status, _, body = self.request("POST", "/api/architecture-decisions", payload)

        self.assertEqual(201, status, body.decode("utf-8"))
        self.assertEqual("", json.loads(body)["decision"]["rationale"])


if __name__ == "__main__":
    unittest.main()
