"""HTTP integration tests for architecture decision follow-up records."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from workflow_studio import make_server


FIRST_ARCHITECTURE = "01-stategraph-agent"
SECOND_ARCHITECTURE = "02-agent-handoff-runtime"
EMPTY_FOLLOW_UP = {
    "reviewers": "",
    "risk": "",
    "owner": "",
    "due_date": "",
    "completed": False,
}


class ArchitectureDecisionFollowUpHttpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(
            prefix="architecture-decision-followups-http-",
            dir=os.environ.get("TMPDIR"),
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
            return response.status, response.read()
        finally:
            connection.close()

    def create_decision(self):
        payload = {
            "first": FIRST_ARCHITECTURE,
            "second": SECOND_ARCHITECTURE,
            "selected": SECOND_ARCHITECTURE,
            "dimensions": ["components", "memory"],
            "conclusion": "采用交接运行时，满足本次任务的可靠移交需求。",
            "rationale": "优先考虑明确的交接边界与状态恢复能力。",
        }
        status, body = self.request("POST", "/api/architecture-decisions", payload)
        self.assertEqual(201, status, body.decode("utf-8"))
        return json.loads(body)["decision"]

    def test_follow_up_defaults_update_reads_and_persists_after_restart(self):
        decision = self.create_decision()
        decision_id = decision["id"]
        self.assertEqual(EMPTY_FOLLOW_UP, decision["follow_up"])

        follow_up = {
            "reviewers": "平台组、运行时组",
            "risk": "迁移期间需保持旧版回滚能力。",
            "owner": "架构负责人",
            "due_date": "2030-01-15",
            "completed": True,
        }
        status, body = self.request(
            "PUT",
            f"/api/architecture-decisions/{decision_id}/follow-up",
            follow_up,
        )
        self.assertEqual(200, status, body.decode("utf-8"))
        updated_decision = json.loads(body)["decision"]
        self.assertEqual(follow_up, updated_decision["follow_up"])

        status, body = self.request(
            "GET", f"/api/architecture-decisions/{decision_id}"
        )
        self.assertEqual(200, status, body.decode("utf-8"))
        self.assertEqual(follow_up, json.loads(body)["decision"]["follow_up"])

        status, body = self.request("GET", "/api/architecture-decisions")
        self.assertEqual(200, status, body.decode("utf-8"))
        self.assertEqual(
            follow_up,
            next(
                record["follow_up"]
                for record in json.loads(body)["decisions"]
                if record["id"] == decision_id
            ),
        )

        self.stop_server()
        self.start_server()
        status, body = self.request(
            "GET", f"/api/architecture-decisions/{decision_id}"
        )
        self.assertEqual(200, status, body.decode("utf-8"))
        self.assertEqual(follow_up, json.loads(body)["decision"]["follow_up"])

        status, body = self.request("GET", "/api/architecture-decisions")
        self.assertEqual(200, status, body.decode("utf-8"))
        self.assertEqual(
            follow_up,
            next(
                record["follow_up"]
                for record in json.loads(body)["decisions"]
                if record["id"] == decision_id
            ),
        )

    def test_legacy_record_without_follow_up_can_be_read_listed_and_updated(self):
        legacy_decision = self.create_decision()
        legacy_decision.pop("follow_up")
        decision_id = legacy_decision["id"]
        decision_path = (
            self.project
            / ".workflow-studio"
            / "architecture-decisions"
            / f"{decision_id}.json"
        )
        self.stop_server()
        decision_path.write_text(
            json.dumps(legacy_decision, ensure_ascii=False), encoding="utf-8"
        )
        self.start_server()

        status, body = self.request(
            "GET", f"/api/architecture-decisions/{decision_id}"
        )
        self.assertEqual(200, status, body.decode("utf-8"))
        self.assertEqual(legacy_decision, json.loads(body)["decision"])

        status, body = self.request("GET", "/api/architecture-decisions")
        self.assertEqual(200, status, body.decode("utf-8"))
        self.assertEqual([legacy_decision], json.loads(body)["decisions"])

        follow_up = {**EMPTY_FOLLOW_UP, "owner": "旧记录负责人"}
        status, body = self.request(
            "PUT",
            f"/api/architecture-decisions/{decision_id}/follow-up",
            follow_up,
        )
        self.assertEqual(200, status, body.decode("utf-8"))
        updated_decision = {**legacy_decision, "follow_up": follow_up}
        self.assertEqual(updated_decision, json.loads(body)["decision"])
        self.assertEqual(
            updated_decision, json.loads(decision_path.read_text(encoding="utf-8"))
        )

    def test_follow_up_rejects_invalid_dates_and_field_types(self):
        decision = self.create_decision()
        route = f"/api/architecture-decisions/{decision['id']}/follow-up"
        valid_payload = {
            "reviewers": "审核组",
            "risk": "",
            "owner": "负责人",
            "due_date": "2030-01-15",
            "completed": False,
        }
        invalid_payloads = [{**valid_payload, "due_date": "2030-02-30"}]
        for field, invalid_value in (
            ("reviewers", ["审核组"]),
            ("risk", 1),
            ("owner", None),
            ("due_date", 20300115),
            ("completed", "false"),
        ):
            invalid_payloads.append({**valid_payload, field: invalid_value})

        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                status, body = self.request("PUT", route, payload)
                self.assertEqual(400, status, body.decode("utf-8"))

    def test_follow_up_update_returns_not_found_for_unknown_decision(self):
        route = "/api/architecture-decisions/00000000000000000000000000000000/follow-up"
        status, body = self.request(
            "PUT",
            route,
            {
                "reviewers": "",
                "risk": "",
                "owner": "",
                "due_date": "",
                "completed": False,
            },
        )

        self.assertEqual(404, status, body.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
