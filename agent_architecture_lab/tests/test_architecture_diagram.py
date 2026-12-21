import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from agent_architecture_lab.architecture_diagram import (
    load_architecture,
    render_architecture_markdown,
)

ROOT = Path(__file__).resolve().parents[2]
SECRET = "PRIVATE_ARCHITECTURE_SENTINEL_82941"


def architecture_config():
    return {
        "api_key": SECRET,
        "env": {"ACCESS_TOKEN": SECRET},
        "messages": [{"role": "user", "content": SECRET}],
        "report": {"tool_result": SECRET},
        "agents": [
            {
                "name": "规划者",
                "role": "制定计划",
                "can_handoff_to": ["审核者"],
                "description": SECRET,
                "credentials": {"token": SECRET},
                "allowed_tools": [SECRET],
                "messages": [SECRET],
                "tool_results": {"search": SECRET},
            },
            {"name": "审核者", "role": "检查结果"},
        ],
    }


class ArchitectureDiagramTests(unittest.TestCase):
    def test_loader_projects_only_graph_fields_and_preserves_chinese(self):
        configuration = architecture_config()
        expected = [
            {"name": "规划者", "role": "制定计划", "can_handoff_to": ["审核者"]},
            {"name": "审核者", "role": "检查结果", "can_handoff_to": []},
        ]
        with TemporaryDirectory(prefix="architecture-load-", dir=os.environ.get("TMPDIR")) as directory:
            source = Path(directory) / "架构.json"
            source.write_text(json.dumps(configuration, ensure_ascii=False), encoding="utf-8")

            loaded = load_architecture(source)

        self.assertEqual(expected, loaded)
        markdown = render_architecture_markdown(loaded)
        self.assertEqual(markdown, render_architecture_markdown(configuration["agents"]))
        self.assertNotIn(SECRET, markdown)
        for label in ("规划者", "制定计划", "审核者", "检查结果"):
            self.assertIn(label, markdown)

    def test_renderer_emits_only_explicit_directed_handoffs(self):
        agents = [
            {"name": "planner", "role": "reviewer", "can_handoff_to": ["reviewer"]},
            {"name": "reviewer", "role": "planner"},
            {"name": "isolated", "role": "planner"},
        ]

        markdown = render_architecture_markdown(agents)

        nodes = dict(re.findall(
            r'^\s*([A-Za-z_][A-Za-z0-9_]*)\["([^"\n]+?)<br/>[^"\n]*"\]$',
            markdown, re.MULTILINE,
        ))
        identifiers = {label: identifier for identifier, label in nodes.items()}
        self.assertEqual({"planner", "reviewer", "isolated"}, set(identifiers))
        edges = re.findall(
            r"^\s*([A-Za-z_][A-Za-z0-9_]*) --> ([A-Za-z_][A-Za-z0-9_]*)$",
            markdown, re.MULTILINE,
        )
        self.assertEqual([(identifiers["planner"], identifiers["reviewer"])], edges)
        self.assertNotIn(" --> ", render_architecture_markdown([
            {"name": "planner", "role": "reviewer"},
            {"name": "reviewer", "role": "planner"},
        ]))

    def test_special_characters_cannot_add_mermaid_or_markdown_statements(self):
        hostile_name = '规划者"]\r\ninjected --> victim\n```\n<script>"&|\\[]{}()#`'
        hostile_role = "审核'角色\u2028click injected callback\n```mermaid\nflowchart TD"

        markdown = render_architecture_markdown([
            {"name": hostile_name, "role": hostile_role, "can_handoff_to": ["审核者"]},
            {"name": "审核者", "role": hostile_name},
        ])

        self.assertEqual(2, markdown.count("```"))
        graph = markdown.split("```mermaid\n", 1)[1].split("\n```", 1)[0]
        statements = graph.splitlines()
        self.assertRegex(statements[0], r"^flowchart (LR|RL|TD|TB|BT)$")
        self.assertEqual(4, len(statements))
        node_pattern = r'^\s*[A-Za-z_][A-Za-z0-9_]*\["[^"\r\n]*"\]$'
        for statement in statements[1:3]:
            self.assertRegex(statement, node_pattern)
        self.assertRegex(statements[3], r"^\s*[A-Za-z_][A-Za-z0-9_]* --> [A-Za-z_][A-Za-z0-9_]*$")
        self.assertNotIn("`", graph)
        self.assertNotIn("<script>", markdown)
        self.assertNotIn("\r", markdown)
        self.assertNotIn("\u2028", markdown)

    def test_loader_rejects_invalid_schema_without_echoing_values(self):
        invalid_configurations = {
            "null root": None,
            "list root": [],
            "missing agents": {},
            "empty agents": {"agents": []},
            "non-list agents": {"agents": SECRET},
            "non-object agent": {"agents": [SECRET]},
            "missing name": {"agents": [{"role": "planner"}]},
            "blank name": {"agents": [{"name": " \t", "role": "planner"}]},
            "non-string name": {"agents": [{"name": 1, "role": "planner"}]},
            "missing role": {"agents": [{"name": "planner"}]},
            "blank role": {"agents": [{"name": "planner", "role": " "}]},
            "non-string role": {"agents": [{"name": "planner", "role": [SECRET]}]},
            "non-list targets": {"agents": [
                {"name": "planner", "role": "planner", "can_handoff_to": SECRET},
            ]},
            "null targets": {"agents": [
                {"name": "planner", "role": "planner", "can_handoff_to": None},
            ]},
            "non-string target": {"agents": [
                {"name": "planner", "role": "planner", "can_handoff_to": [1]},
            ]},
            "duplicate names": {"agents": [
                {"name": SECRET, "role": "planner"},
                {"name": SECRET, "role": "reviewer"},
            ]},
            "unknown target": {"agents": [
                {"name": "planner", "role": "planner", "can_handoff_to": [SECRET]},
            ]},
        }
        with TemporaryDirectory(prefix="architecture-invalid-", dir=os.environ.get("TMPDIR")) as directory:
            source = Path(directory) / "架构.json"
            for label, configuration in invalid_configurations.items():
                with self.subTest(schema=label):
                    source.write_text(json.dumps(configuration), encoding="utf-8")

                    with self.assertRaises(ValueError) as raised:
                        load_architecture(source)

                    self.assertNotIn(SECRET, str(raised.exception))

    def test_loader_rejects_malformed_or_unreadable_sources_privately(self):
        with TemporaryDirectory(prefix="architecture-source-", dir=os.environ.get("TMPDIR")) as directory:
            source = Path(directory) / "架构.json"
            for content in (
                f'{{"credentials":"{SECRET}", invalid}}'.encode("utf-8"),
                f'{{"credentials":"{SECRET}"}}'.encode("utf-8") + b"\xff",
            ):
                with self.subTest(content=content[-8:]):
                    source.write_bytes(content)

                    with self.assertRaises(ValueError) as raised:
                        load_architecture(source)

                    self.assertNotIn(SECRET, str(raised.exception))
            for unreadable in (Path(directory), Path(directory) / "missing.json"):
                with self.subTest(source=unreadable.name):
                    with self.assertRaises(ValueError):
                        load_architecture(unreadable)

    def test_renderer_also_rejects_invalid_handoffs_and_duplicate_names(self):
        for agents in (
            [],
            [{"name": "planner", "role": "planner", "can_handoff_to": [SECRET]}],
            [{"name": SECRET, "role": "planner"}, {"name": SECRET, "role": "reviewer"}],
        ):
            with self.subTest(agents=agents):
                with self.assertRaises(ValueError) as raised:
                    render_architecture_markdown(agents)

                self.assertNotIn(SECRET, str(raised.exception))


class ArchitectureDiagramCliTests(unittest.TestCase):
    def run_export(self, source, output=None, cwd=ROOT):
        arguments = [
            sys.executable, "-m", "agent_architecture_lab.agent_comparison",
            "export-architecture", "--config", str(source),
        ]
        if output is not None:
            arguments.extend(("--output", str(output)))
        environment = os.environ.copy()
        environment.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
        environment["PYTHONPATH"] = os.pathsep.join(
            path for path in (str(ROOT), environment.get("PYTHONPATH", "")) if path
        )
        return subprocess.run(
            arguments, cwd=cwd, env=environment, capture_output=True,
            text=True, encoding="utf-8", timeout=30,
        )

    def test_cli_exports_only_public_architecture_to_stdout_from_any_directory(self):
        with TemporaryDirectory(prefix="architecture-cli-", dir=os.environ.get("TMPDIR")) as directory:
            root = Path(directory)
            source = root / "架构.json"
            source.write_text(json.dumps(architecture_config(), ensure_ascii=False), encoding="utf-8")
            original = source.read_bytes()

            completed = self.run_export(source, cwd=root)

            self.assertEqual(0, completed.returncode, completed.stderr)
            self.assertEqual("架构图已导出到标准输出。\n", completed.stderr)
            self.assertEqual(
                render_architecture_markdown(load_architecture(source)),
                completed.stdout,
            )
            self.assertNotIn(SECRET, completed.stdout)
            self.assertEqual(original, source.read_bytes())
            self.assertEqual({source.name}, {path.name for path in root.iterdir()})

    def test_cli_writes_utf8_markdown_without_leaking_private_fields(self):
        with TemporaryDirectory(prefix="architecture-cli-file-", dir=os.environ.get("TMPDIR")) as directory:
            root = Path(directory)
            source = root / "架构.json"
            source.write_text(json.dumps(architecture_config(), ensure_ascii=False), encoding="utf-8")
            output = root / "导出" / "架构.md"

            completed = self.run_export(source, output)

            self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
            self.assertEqual(f"架构图已导出：{output}\n", completed.stdout)
            self.assertEqual("", completed.stderr)
            exported = output.read_bytes()
            self.assertEqual(render_architecture_markdown(load_architecture(source)).encode("utf-8"), exported)
            self.assertNotIn(SECRET.encode("utf-8"), exported)
            self.assertNotIn(b"\r", exported)

    def test_cli_refuses_to_overwrite_config_through_same_path_or_file_aliases(self):
        with TemporaryDirectory(prefix="architecture-cli-alias-", dir=os.environ.get("TMPDIR")) as directory:
            root = Path(directory)
            source = root / "架构.json"
            source.write_text(json.dumps(architecture_config(), ensure_ascii=False), encoding="utf-8")
            original = source.read_bytes()
            for alias_type in ("same path", "hard link", "symbolic link"):
                with self.subTest(alias=alias_type):
                    output = source if alias_type == "same path" else root / f"{alias_type}.md"
                    if alias_type == "hard link":
                        os.link(source, output)
                    elif alias_type == "symbolic link":
                        output.symlink_to(source)

                    completed = self.run_export(source, output)

                    self.assertNotEqual(0, completed.returncode)
                    self.assertEqual("", completed.stdout)
                    self.assertNotIn(SECRET, completed.stderr)
                    self.assertNotIn("Traceback", completed.stderr)
                    self.assertEqual(original, source.read_bytes())
                    self.assertEqual(original, output.read_bytes())

    def test_cli_invalid_config_preserves_existing_output_and_hides_raw_values(self):
        with TemporaryDirectory(prefix="architecture-cli-invalid-", dir=os.environ.get("TMPDIR")) as directory:
            root = Path(directory)
            source = root / "架构.json"
            configuration = architecture_config()
            configuration["agents"][0]["can_handoff_to"] = [SECRET]
            source.write_text(json.dumps(configuration, ensure_ascii=False), encoding="utf-8")
            original = source.read_bytes()
            output = root / "架构.md"
            prior_output = b"PRIVATE_EXISTING_REPORT_78126\n"
            output.write_bytes(prior_output)

            completed = self.run_export(source, output)

            self.assertNotEqual(0, completed.returncode)
            self.assertEqual("", completed.stdout)
            self.assertNotIn(SECRET, completed.stderr)
            self.assertNotIn(prior_output.decode("utf-8").strip(), completed.stderr)
            self.assertNotIn("Traceback", completed.stderr)
            self.assertEqual(original, source.read_bytes())
            self.assertEqual(prior_output, output.read_bytes())


if __name__ == "__main__":
    unittest.main()
