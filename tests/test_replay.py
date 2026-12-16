from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
from threading import Thread
from unittest import TestCase

from replay_viewer import make_server
from shared_sdk.trace import ARCHITECTURES, MAX_BYTES, decode_trace, load_trace, validate_trace, write_trace


class TraceTests(TestCase):
    def test_trace_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "trace.json"
            write_trace(file, ARCHITECTURES[0], [{"kind": "node", "label": "检查"}])
            self.assertEqual(load_trace(file)["events"], [{"sequence": 1, "kind": "node", "label": "检查"}])

    def test_sequence_and_version_validation(self):
        trace = {"version": 1, "architecture": ARCHITECTURES[0],
                 "events": [{"sequence": True, "kind": "node", "label": "check"}]}
        with self.assertRaisesRegex(ValueError, "sequence"):
            validate_trace(trace)
        trace["version"] = True
        with self.assertRaisesRegex(ValueError, "version"):
            validate_trace(trace)

    def test_tree_parent_order_and_duplicate_ids(self):
        root = {"kind": "tree_node", "label": "root", "data": {"id": "a", "parent": None, "visits": 10}}
        child = {"kind": "tree_node", "label": "child", "data": {"id": "b", "parent": "a", "visits": 3}}
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "tree.json"
            write_trace(target, ARCHITECTURES[5], [root, child])
            self.assertEqual(load_trace(target)["events"][1]["data"]["id"], "b")
            for events in ([child, root], [root, root]):
                with self.assertRaisesRegex(ValueError, "tree node"):
                    write_trace(target, ARCHITECTURES[5], events)

    def test_invalid_data_and_nan(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "trace.json"
            for data in (["invalid"], {"score": float("nan")}):
                with self.subTest(data=data), self.assertRaises(ValueError):
                    write_trace(target, ARCHITECTURES[0], [{"kind": "node", "label": "A", "data": data}])

    def test_size_cap_precedes_parse(self):
        with self.assertRaisesRegex(ValueError, "size limit"):
            decode_trace(b"x" * (MAX_BYTES + 1))


class ReplayTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.traces = self.root / "traces"
        self.traces.mkdir()
        self.server = make_server(self.traces, port=0)
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def request(self, route, headers=None):
        conn = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            conn.request("GET", route, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def add_comparison_run(self, architecture, stats):
        run_directory = self.traces / architecture
        run_directory.mkdir(parents=True)
        trace_path = run_directory / "trace.json"
        write_trace(trace_path, architecture, [{"kind": "demo", "label": architecture}])
        (run_directory / "stats.json").write_text(json.dumps(stats), encoding="utf-8")
        return load_trace(trace_path)

    def test_static_page_and_security_headers(self):
        status, headers, body = self.request("/replay")
        self.assertEqual(status, 200)
        self.assertEqual(
            headers["Content-Security-Policy"],
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn(b'<html lang="zh-CN">', body)
        self.assertIn("智能体架构实验室回放".encode(), body)
        self.assertIn("打开 JSON 文件".encode(), body)
        self.assertIn(b'"aria-label":title', body)
        self.assertIn("MCTS 搜索树".encode(), body)

    def test_rejects_unexpected_host(self):
        self.assertEqual(self.request("/", {"Host": "example.invalid"})[0], 403)

    def test_lists_and_loads_all_architectures(self):
        generated = os.environ.get("LAB_TEST_TRACES")
        for name in ARCHITECTURES:
            destination = self.traces / f"{name}.json"
            if generated:
                destination.write_bytes((Path(generated) / destination.name).read_bytes())
            else:
                write_trace(destination, name, [{"kind": "demo", "label": name}])
        status, _, body = self.request("/api/traces")
        self.assertEqual(status, 200)
        names = json.loads(body)
        self.assertEqual(names, [f"{name}.json" for name in ARCHITECTURES])
        for name, filename in zip(ARCHITECTURES, names):
            with self.subTest(architecture=name):
                status, _, body = self.request("/api/traces/" + filename)
                self.assertEqual(status, 200)
                trace = validate_trace(json.loads(body))
                self.assertEqual(trace["architecture"], name)
                if generated:
                    self.assertGreater(len(trace["events"]), 1)

    def test_discovers_and_loads_nested_traces(self):
        traces = {
            architecture: self.add_comparison_run(architecture, {"elapsed_ms": index})
            for index, architecture in enumerate(ARCHITECTURES, start=1)
        }

        status, _, body = self.request("/api/traces")
        self.assertEqual(status, 200)
        names = json.loads(body)
        expected_names = [f"{architecture}/trace.json" for architecture in ARCHITECTURES]
        self.assertEqual(names, expected_names)

        for architecture, filename in zip(ARCHITECTURES, names):
            with self.subTest(architecture=architecture):
                status, _, body = self.request("/api/traces/" + filename)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body), traces[architecture])

    def test_lists_comparison_runs_with_stats_and_nested_trace_names(self):
        stats_by_architecture = {
            architecture: {"elapsed_ms": index, "tool_calls": index + 1}
            for index, architecture in enumerate(ARCHITECTURES, start=1)
        }
        for architecture, stats in stats_by_architecture.items():
            self.add_comparison_run(architecture, stats)

        status, _, body = self.request("/api/comparison/runs")
        self.assertEqual(status, 200)
        self.assertEqual(
            json.loads(body),
            [
                {
                    "name": architecture,
                    "architecture": architecture,
                    "trace": f"{architecture}/trace.json",
                    "stats": stats_by_architecture[architecture],
                }
                for architecture in ARCHITECTURES
            ],
        )

    def test_comparison_replay_page_has_independent_step_controls(self):
        status, headers, body = self.request("/replay/compare")

        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn(b'id="stategraph-step"', body)
        self.assertIn(b'id="handoff-step"', body)
        self.assertIn(b'id="stategraph-play"', body)
        self.assertIn(b'id="handoff-play"', body)
        self.assertGreaterEqual(body.count(b'type="range"'), 2)

    def test_malformed_trace_is_rejected(self):
        (self.traces / "bad.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.request("/api/traces/bad.json")[0], 422)

    def test_encoded_parent_path_is_rejected(self):
        (self.root / "outside.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.request("/api/traces/%2e%2e%2foutside.json")[0], 404)

    def test_non_trace_files_are_not_served(self):
        (self.traces / "note.txt").write_text("example", encoding="utf-8")
        self.assertEqual(json.loads(self.request("/api/traces")[2]), [])
        self.assertEqual(self.request("/api/traces/note.txt")[0], 404)
