"""HTTP integration tests for anonymous architecture decision sharing."""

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


class ArchitectureDecisionShareHttpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(
            prefix="architecture-decision-share-http-", dir=os.environ.get("TMPDIR")
        )
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name) / "project"
        self.project.mkdir()
        self.server = make_server(self.project, port=0)
        self.thread = Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": .01},
            daemon=True,
        )
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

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

    def test_anonymous_share_page_loads_complete_read_only_decision(self):
        payload = self.decision_payload()
        status, _, body = self.request("POST", "/api/architecture-decisions", payload)
        self.assertEqual(201, status, body.decode("utf-8"))
        decision = json.loads(body)["decision"]

        status, headers, body = self.request(
            "GET", f"/architecture-decisions/share/{decision['id']}"
        )
        page = body.decode("utf-8")
        self.assertEqual(200, status, page)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("架构决策记录", page)
        self.assertIn("只读分享", page)
        self.assertIn('id="decision-detail"', page)
        self.assertIn("recordIdFromPath", page)
        self.assertIn("/api/architecture-decisions/", page)
        self.assertNotIn("<form", page.lower())
        self.assertNotIn("<input", page.lower())

        status, _, body = self.request(
            "GET", f"/api/architecture-decisions/{decision['id']}"
        )
        self.assertEqual(200, status, body.decode("utf-8"))
        loaded = json.loads(body)["decision"]
        self.assertEqual(decision, loaded)

        comparison = compare_architectures(payload["first"], payload["second"])
        expected_dimensions = [
            row
            for row in comparison["differences"]
            if row["key"] in payload["dimensions"]
        ]
        self.assertEqual(expected_dimensions, loaded["dimensions"])
        self.assertEqual(payload["conclusion"], loaded["conclusion"])
        self.assertEqual(payload["rationale"], loaded["rationale"])

    def test_share_page_returns_404_for_unknown_decision(self):
        status, headers, body = self.request(
            "GET", "/architecture-decisions/share/00000000000000000000000000000000"
        )

        self.assertEqual(404, status, body.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
