"""HTTP integration tests for anonymous architecture decision print views."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from architecture_backend.comparison import compare_architectures
from workflow_studio import make_server


FIRST_ARCHITECTURE = "01-stategraph-agent"
SECOND_ARCHITECTURE = "02-agent-handoff-runtime"


class ArchitectureDecisionPrintHttpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(
            prefix="architecture-decision-print-http-", dir=os.environ.get("TMPDIR")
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

    def create_decision(self):
        payload = self.decision_payload()
        status, _, body = self.request("POST", "/api/architecture-decisions", payload)
        self.assertEqual(201, status, body.decode("utf-8"))
        return payload, json.loads(body)["decision"]

    def test_print_view_renders_decision_and_preserves_existing_pages(self):
        payload, decision = self.create_decision()
        status, headers, body = self.request(
            "GET", f"/architecture-decisions/{decision['id']}/print"
        )
        page = body.decode("utf-8")

        self.assertEqual(200, status, page)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertRegex(page, r"(?is)<title>[^<]*架构决策记录[^<]*</title>")
        self.assertNotIn("正在载入决策记录", page)

        comparison = compare_architectures(payload["first"], payload["second"])
        expected_dimensions = [
            row
            for row in comparison["differences"]
            if row["key"] in payload["dimensions"]
        ]
        self.assertIn(comparison["first"]["name"], page)
        self.assertIn(comparison["second"]["name"], page)
        self.assertIn(comparison["first"]["summary"], page)
        self.assertIn(comparison["second"]["summary"], page)
        for dimension in expected_dimensions:
            self.assertIn(dimension["label"], page)
        self.assertIn(payload["conclusion"], page)
        self.assertIn(payload["rationale"], page)

        self.assertRegex(page, r"(?is)@media\s+print\s*\{.*?display\s*:\s*none")
        self.assertRegex(
            page,
            r"(?is)@media\s+print\s*\{.*?(?:nav|navigation|no-print|screen-only)[^{]*\{[^}]*display\s*:\s*none",
        )
        self.assertRegex(
            page,
            r"(?is)@media\s+print\s*\{.*?(?:actions?|toolbar|no-print|screen-only)[^{]*\{[^}]*display\s*:\s*none",
        )

    def test_print_view_returns_404_for_unknown_decision(self):
        status, _, body = self.request(
            "GET", "/architecture-decisions/00000000000000000000000000000000/print"
        )

        self.assertEqual(404, status, body.decode("utf-8"))

    def test_existing_detail_and_share_routes_still_load(self):
        _, decision = self.create_decision()
        for route in (
            f"/architecture-decisions/{decision['id']}",
            f"/architecture-decisions/share/{decision['id']}",
        ):
            with self.subTest(route=route):
                status, headers, body = self.request("GET", route)
                self.assertEqual(200, status, body.decode("utf-8"))
                self.assertIn("text/html", headers.get("Content-Type", ""))


if __name__ == "__main__":
    unittest.main()
