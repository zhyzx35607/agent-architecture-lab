import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from agent_architecture_lab.architecture_diagram import (
    build_handoff_graph as diagram_build_handoff_graph,
    export_handoff_path_json as diagram_export_handoff_path_json,
    find_handoff_path as diagram_find_handoff_path,
    render_handoff_path_markdown as diagram_render_handoff_path_markdown,
)
from agent_architecture_lab.handoff_path import (
    build_handoff_graph,
    export_handoff_path_json,
    find_handoff_path,
    find_shortest_handoff_path,
    query_handoff_path,
    render_handoff_path_markdown,
)


ROOT = Path(__file__).resolve().parents[2]


def agent(name, targets=None):
    return {
        "name": name,
        "role": f"{name} role",
        "can_handoff_to": list(targets or []),
    }


class HandoffPathTests(unittest.TestCase):
    def test_build_graph_and_find_directed_path(self):
        agents = [
            agent("target"),
            agent("source", ["target"]),
            agent("isolated"),
        ]

        self.assertEqual(build_handoff_graph(agents), {
            "isolated": [],
            "source": ["target"],
            "target": [],
        })
        self.assertEqual(find_handoff_path(agents, "source", "target"), {
            "status": "found",
            "path": ["source", "target"],
            "shortest_paths": 1,
        })

    def test_reverse_direction_is_not_inferred(self):
        agents = [agent("source", ["target"]), agent("target")]

        self.assertEqual(find_handoff_path(agents, "target", "source"), {
            "status": "unreachable",
            "path": [],
            "shortest_paths": 0,
        })

    def test_equal_shortest_paths_are_stable_and_counted(self):
        agents = [
            agent("target"),
            agent("z", ["target"]),
            agent("source", ["z", "a", "a"]),
            agent("a", ["target"]),
        ]
        expected = {
            "status": "found",
            "path": ["source", "a", "target"],
            "shortest_paths": 2,
        }

        self.assertEqual(find_handoff_path(agents, "source", "target"), expected)
        self.assertEqual(
            find_handoff_path(list(reversed(agents)), "source", "target"), expected,
        )

    def test_missing_same_and_unreachable_statuses(self):
        agents = [agent("source"), agent("target"), agent("other")]

        self.assertEqual(find_handoff_path(agents, "missing", "target"), {
            "status": "missing_source", "path": [], "shortest_paths": 0,
        })
        self.assertEqual(find_handoff_path(agents, "source", "missing"), {
            "status": "missing_target", "path": [], "shortest_paths": 0,
        })
        self.assertEqual(find_handoff_path(agents, "source", "source"), {
            "status": "same", "path": ["source"], "shortest_paths": 1,
        })
        self.assertEqual(find_handoff_path(agents, "source", "target"), {
            "status": "unreachable", "path": [], "shortest_paths": 0,
        })

    def test_duplicate_edges_do_not_inflate_shortest_path_count(self):
        agents = [
            agent("source", ["middle", "middle"]),
            agent("middle", ["target", "target"]),
            agent("target"),
        ]

        self.assertEqual(find_handoff_path(agents, "source", "target"), {
            "status": "found",
            "path": ["source", "middle", "target"],
            "shortest_paths": 1,
        })

    def test_aliases_and_architecture_diagram_wrappers_delegate(self):
        agents = [agent("source", ["target"]), agent("target")]
        expected = find_handoff_path(agents, "source", "target")

        self.assertEqual(find_shortest_handoff_path(agents, "source", "target"), expected)
        self.assertEqual(query_handoff_path(agents, "source", "target"), expected)
        self.assertEqual(diagram_build_handoff_graph(agents), build_handoff_graph(agents))
        self.assertEqual(diagram_find_handoff_path(agents, "source", "target"), expected)

    def test_json_export_is_stable_and_utf8(self):
        result = {
            "shortest_paths": 2,
            "path": ["开始", "结束"],
            "status": "found",
        }
        expected = (
            '{\n'
            '  "path": [\n'
            '    "开始",\n'
            '    "结束"\n'
            '  ],\n'
            '  "shortest_paths": 2,\n'
            '  "status": "found"\n'
            '}\n'
        )

        self.assertEqual(export_handoff_path_json(result), expected)
        self.assertEqual(
            diagram_export_handoff_path_json(result),
            export_handoff_path_json(result),
        )
        self.assertEqual(json.loads(expected), result)

    def test_markdown_export_escapes_path_names_and_is_stable(self):
        hostile = "审核`*[]\\\n<script>"
        result = {
            "status": "found",
            "path": ["开始", hostile, "结束"],
            "shortest_paths": 1,
        }

        markdown = render_handoff_path_markdown(result)
        self.assertEqual(markdown, render_handoff_path_markdown(dict(reversed(result.items()))))
        self.assertEqual(markdown, diagram_render_handoff_path_markdown(result))
        self.assertIn("- 状态：`found`", markdown)
        self.assertIn("- 最短路径数量：1", markdown)
        self.assertNotIn("<script>", markdown)
        self.assertNotIn("\n<script>", markdown)
        self.assertIn(r"审核\`\*\[\]\\", markdown)
        self.assertTrue(markdown.endswith("\n"))


class HandoffPathCliTests(unittest.TestCase):
    def run_cli(self, *arguments):
        environment = os.environ.copy()
        environment.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
        environment["PYTHONPATH"] = os.pathsep.join(
            path for path in (str(ROOT), environment.get("PYTHONPATH", "")) if path
        )
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "agent_architecture_lab.agent_comparison",
                "handoff-path",
                *map(str, arguments),
            ],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def write_config(self, path):
        path.write_text(
            json.dumps(
                {
                    "agents": [
                        agent("source", ["worker", "researcher"]),
                        agent("worker", ["target"]),
                        agent("researcher", ["target"]),
                        agent("target"),
                        agent("isolated"),
                    ]
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def test_cli_reports_directed_shortest_paths_and_statuses(self):
        with TemporaryDirectory(prefix="handoff-path-cli-") as directory:
            config = Path(directory) / "architecture.json"
            self.write_config(config)

            cases = (
                (
                    ("--from", "source", "--to", "target"),
                    (
                        "查询结果：已找到",
                        "展示路径：source → researcher → target",
                        "共有 2 条等长最短路径；仅展示其中一条。",
                    ),
                ),
                (
                    ("--from", "target", "--to", "source"),
                    (
                        "查询结果：不可达",
                        "结果：不存在从“target”到“source”的显式交接路径。",
                    ),
                ),
                (
                    ("--from", "missing", "--to", "target"),
                    (
                        "查询结果：入口角色不存在",
                        "结果：找不到入口角色“missing”，请检查配置中的 name。",
                    ),
                ),
                (
                    ("--from", "source", "--to", "missing"),
                    (
                        "查询结果：目标角色不存在",
                        "结果：找不到目标角色“missing”，请检查配置中的 name。",
                    ),
                ),
            )

            for query, expected_fragments in cases:
                with self.subTest(query=query):
                    completed = self.run_cli(
                        "--config", config, *query
                    )

                    self.assertEqual(0, completed.returncode, completed.stderr)
                    self.assertEqual("", completed.stderr)
                    self.assertIn(
                        "路径方向：仅沿配置中 can_handoff_to 显式声明的单向交接关系",
                        completed.stdout,
                    )
                    for fragment in expected_fragments:
                        self.assertIn(fragment, completed.stdout)

    def test_cli_exports_only_selected_path_to_nested_markdown_and_mermaid(self):
        with TemporaryDirectory(prefix="handoff-path-cli-export-") as directory:
            root = Path(directory)
            config = root / "architecture.json"
            markdown = root / "reports" / "nested" / "handoff.md"
            mermaid = root / "diagrams" / "nested" / "handoff.mmd"
            self.write_config(config)

            completed = self.run_cli(
                "--config",
                config,
                "--from",
                "source",
                "--to",
                "target",
                "--markdown-output",
                markdown,
                "--mermaid-output",
                mermaid,
            )

            markdown_text = markdown.read_text(encoding="utf-8")
            mermaid_text = mermaid.read_text(encoding="utf-8")

        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual("", completed.stderr)
        self.assertIn("展示路径：`source → researcher → target`", markdown_text)
        self.assertIn("- `source` → `researcher`", markdown_text)
        self.assertIn("- `researcher` → `target`", markdown_text)
        self.assertNotIn("worker", markdown_text)
        self.assertNotIn("isolated", markdown_text)
        self.assertIn('agent_0["source<br/>职责：source role"]', mermaid_text)
        self.assertIn('agent_1["researcher<br/>职责：researcher role"]', mermaid_text)
        self.assertIn('agent_2["target<br/>职责：target role"]', mermaid_text)
        self.assertIn("agent_0 --> agent_1", mermaid_text)
        self.assertIn("agent_1 --> agent_2", mermaid_text)
        self.assertNotIn("worker", mermaid_text)
        self.assertNotIn("isolated", mermaid_text)
        self.assertNotIn("\r", markdown_text)
        self.assertNotIn("\r", mermaid_text)

    def test_cli_refuses_markdown_and_mermaid_outputs_overwriting_config_or_aliases(self):
        with TemporaryDirectory(prefix="handoff-path-cli-overwrite-") as directory:
            root = Path(directory)
            for output_kind, option in (
                ("markdown", "--markdown-output"),
                ("mermaid", "--mermaid-output"),
            ):
                for alias_kind in ("direct", "symlink", "hardlink"):
                    with self.subTest(output=output_kind, alias=alias_kind):
                        source = root / f"{output_kind}-{alias_kind}-config.json"
                        self.write_config(source)
                        original = source.read_bytes()
                        if alias_kind == "direct":
                            output = source
                        else:
                            suffix = ".md" if output_kind == "markdown" else ".mmd"
                            output = root / f"{output_kind}-{alias_kind}{suffix}"
                            try:
                                if alias_kind == "symlink":
                                    output.symlink_to(source)
                                else:
                                    output.hardlink_to(source)
                            except (OSError, NotImplementedError, AttributeError):
                                continue

                        completed = self.run_cli(
                            "--config",
                            source,
                            "--from",
                            "source",
                            "--to",
                            "target",
                            option,
                            output,
                        )

                        self.assertEqual(2, completed.returncode)
                        self.assertEqual("", completed.stdout)
                        self.assertIn(
                            "交接路径查询失败：请检查架构 JSON 配置、角色名称及输出路径。",
                            completed.stderr,
                        )
                        self.assertNotIn("Traceback", completed.stderr)
                        self.assertEqual(original, source.read_bytes())
                        self.assertEqual(original, output.read_bytes())


if __name__ == "__main__":
    unittest.main()
