import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from agent_architecture_lab.architecture_compare import (
    compare_architecture_configs,
    compare_architectures,
    render_architecture_comparison_markdown,
    render_architecture_comparison_terminal,
)
from agent_architecture_lab.architecture_diagram import load_architecture


ROOT = Path(__file__).resolve().parents[2]


def _write_config(path, agents):
    path.write_text(
        json.dumps(
            {
                "agents": agents,
                "description": "Ignored metadata mentioning planner and reviewer.",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


class ArchitectureCompareTests(unittest.TestCase):
    def test_compare_config_reports_categories_and_directional_handoff_changes(self):
        before_agents = [
            {
                "name": "planner",
                "role": "Plan work and hand it off to reviewer.",
                "can_handoff_to": ["reviewer"],
            },
            {"name": "reviewer", "role": "Review planner output."},
            {"name": "retired", "role": "No longer used."},
        ]
        after_agents = [
            {
                "name": "planner",
                "role": "Plan work and describe handoff to reviewer.",
                "can_handoff_to": [],
            },
            {
                "name": "reviewer",
                "role": "Review planner output.",
                "can_handoff_to": ["planner"],
            },
            {
                "name": "new-agent",
                "role": "May hand off to planner when the role calls for it.",
            },
        ]
        with TemporaryDirectory(prefix="architecture-compare-") as directory:
            root = Path(directory)
            before_path = root / "before.json"
            after_path = root / "after.json"
            _write_config(before_path, before_agents)
            _write_config(after_path, after_agents)

            result = compare_architecture_configs(before_path, after_path)

        self.assertTrue(result["has_changes"])
        self.assertEqual(
            [{"name": "new-agent", "role": after_agents[2]["role"], "can_handoff_to": []}],
            result["added_agents"],
        )
        self.assertEqual(
            [{"name": "retired", "role": "No longer used.", "can_handoff_to": []}],
            result["removed_agents"],
        )
        self.assertEqual(
            [{
                "name": "planner",
                "before_role": before_agents[0]["role"],
                "after_role": after_agents[0]["role"],
            }],
            result["edited_agents"],
        )
        self.assertEqual(
            [{"source": "reviewer", "target": "planner"}],
            result["added_handoffs"],
        )
        self.assertEqual(
            [{"source": "planner", "target": "reviewer"}],
            result["removed_handoffs"],
        )

    def test_renamed_agent_is_reported_as_removal_and_addition(self):
        result = compare_architectures(
            [{"name": "planner", "role": "Plan work."}],
            [{"name": "project planner", "role": "Plan work."}],
        )

        self.assertEqual(["planner"], [agent["name"] for agent in result["removed_agents"]])
        self.assertEqual(
            ["project planner"],
            [agent["name"] for agent in result["added_agents"]],
        )
        self.assertEqual([], result["edited_agents"])
        self.assertIn(
            "按 Agent 名称精确匹配；重命名会显示为移除和新增。",
            render_architecture_comparison_terminal(result),
        )

    def test_compare_accepts_normalized_agent_lists_from_existing_loader(self):
        with TemporaryDirectory(prefix="architecture-compare-shapes-") as directory:
            source = Path(directory) / "architecture.json"
            _write_config(source, [
                {"name": "planner", "role": "Mention reviewer in prose."},
                {"name": "reviewer", "role": "Mention planner in prose."},
            ])
            normalized_agents = load_architecture(source)

        result = compare_architectures(normalized_agents, normalized_agents)

        self.assertFalse(result["has_changes"])
        self.assertEqual([], result["added_handoffs"])
        self.assertEqual([], result["removed_handoffs"])

    def test_unchanged_config_has_explicit_no_change_status(self):
        agents = [
            {"name": "planner", "role": "Can hand off to reviewer."},
            {"name": "reviewer", "role": "Receives planner work."},
        ]
        with TemporaryDirectory(prefix="architecture-compare-same-") as directory:
            root = Path(directory)
            before_path = root / "before.json"
            after_path = root / "after.json"
            _write_config(before_path, agents)
            _write_config(after_path, agents)

            result = compare_architecture_configs(before_path, after_path)

        self.assertEqual(
            {
                "added_agents": [],
                "removed_agents": [],
                "edited_agents": [],
                "added_handoffs": [],
                "removed_handoffs": [],
                "has_changes": False,
            },
            result,
        )
        self.assertIn("没有架构变化。", render_architecture_comparison_terminal(result))

    def test_agent_and_handoff_order_and_duplicate_edges_do_not_change_architecture(self):
        agents = [
            {
                "name": "planner",
                "role": "Plan work.",
                "can_handoff_to": ["reviewer", "worker"],
            },
            {"name": "reviewer", "role": "Review work.", "can_handoff_to": ["planner"]},
            {"name": "worker", "role": "Execute work."},
        ]
        variants = {
            "agent_order": list(reversed(agents)),
            "handoff_order": [
                dict(agent, can_handoff_to=list(reversed(agent.get("can_handoff_to", []))))
                for agent in agents
            ],
            "duplicate_edges": [
                dict(agent, can_handoff_to=agent.get("can_handoff_to", []) * 2)
                for agent in agents
            ],
        }

        for variant, reordered_agents in variants.items():
            with self.subTest(variant=variant):
                self.assertEqual(
                    {
                        "added_agents": [],
                        "removed_agents": [],
                        "edited_agents": [],
                        "added_handoffs": [],
                        "removed_handoffs": [],
                        "has_changes": False,
                    },
                    compare_architectures(agents, reordered_agents),
                )

    def test_terminal_flattens_multiline_names_roles_and_handoff_endpoints(self):
        before_agents = [
            {
                "name": "shared\u2028agent",
                "role": "old\nrole",
                "can_handoff_to": ["retired\r\nagent"],
            },
            {"name": "retired\r\nagent", "role": "old\nrole"},
        ]
        after_agents = [
            {
                "name": "shared\u2028agent",
                "role": "new\nrole",
                "can_handoff_to": ["new\nagent"],
            },
            {"name": "new\nagent", "role": "new\nrole"},
        ]

        terminal = render_architecture_comparison_terminal(
            compare_architectures(before_agents, after_agents)
        )

        self.assertEqual(
            [
                "  - new agent：new role",
                "  - retired agent：old role",
                "  - shared agent：old role → new role",
                "  - shared agent → new agent",
                "  - shared agent → retired agent",
            ],
            [line for line in terminal.splitlines() if line.startswith("  - ")],
        )
        for value in ("shared\u2028agent", "retired\r\nagent", "new\nagent", "old\nrole", "new\nrole"):
            with self.subTest(value=value):
                self.assertNotIn(value, terminal)

    def test_renderers_remove_non_printable_control_characters(self):
        before_agents = [
            {
                "name": "shared\x1b[31magent",
                "role": "old\x00 role",
                "can_handoff_to": ["target\x07agent"],
            },
            {"name": "target\x07agent", "role": "old role"},
        ]
        after_agents = [
            {
                "name": "shared\x1b[31magent",
                "role": "new\x00 role",
                "can_handoff_to": [],
            },
            {"name": "target\x07agent", "role": "new role"},
        ]

        result = compare_architectures(before_agents, after_agents)
        terminal = render_architecture_comparison_terminal(result)
        markdown = render_architecture_comparison_markdown(result)

        for control in ("\x1b", "\x00", "\x07"):
            with self.subTest(control=repr(control)):
                self.assertNotIn(control, terminal)
                self.assertNotIn(control, markdown)

    def test_markdown_escapes_html_backslashes_and_pipes_in_every_category(self):
        name_suffix = "<reviewer>\\|名称\n续行"
        before_role = "基线<role>\\|职责 & *文字* [link](target) `code`"
        after_role = "当前<role>\\|职责 & *文字* [link](target) `code`"
        before_agents = [
            {
                "name": f"修改{name_suffix}",
                "role": before_role,
                "can_handoff_to": [f"移除{name_suffix}"],
            },
            {"name": f"移除{name_suffix}", "role": before_role},
        ]
        after_agents = [
            {
                "name": f"修改{name_suffix}",
                "role": after_role,
                "can_handoff_to": [f"新增{name_suffix}"],
            },
            {"name": f"新增{name_suffix}", "role": after_role},
        ]

        markdown = render_architecture_comparison_markdown(
            compare_architectures(before_agents, after_agents)
        )

        escaped_suffix = r"&lt;reviewer&gt;\\\|名称 续行"
        escaped_before = r"基线&lt;role&gt;\\\|职责 &amp; \*文字\* \[link\]\(target\) \`code\`"
        escaped_after = r"当前&lt;role&gt;\\\|职责 &amp; \*文字\* \[link\]\(target\) \`code\`"
        for row in (
            f"| 新增{escaped_suffix} | {escaped_after} |",
            f"| 移除{escaped_suffix} | {escaped_before} |",
            f"| 修改{escaped_suffix} | {escaped_before} | {escaped_after} |",
            f"| 修改{escaped_suffix} | 新增{escaped_suffix} |",
            f"| 修改{escaped_suffix} | 移除{escaped_suffix} |",
        ):
            with self.subTest(row=row):
                self.assertIn(row, markdown.splitlines())
        self.assertNotIn("<reviewer>", markdown)
        self.assertNotIn("<role>", markdown)


class ArchitectureCompareCliTests(unittest.TestCase):
    def run_cli(self, *arguments, command="compare-architecture"):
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
                command,
                *map(str, arguments),
            ],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def test_cli_reports_no_changes_for_identical_supported_configs(self):
        agents = [
            {"name": "planner", "role": "Can hand off to reviewer."},
            {"name": "reviewer", "role": "Receives planner work."},
        ]
        with TemporaryDirectory(prefix="architecture-compare-cli-") as directory:
            root = Path(directory)
            before_path = root / "before.json"
            after_path = root / "after.json"
            _write_config(before_path, agents)
            _write_config(after_path, agents)

            completed = self.run_cli("--before", before_path, "--after", after_path)

        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual("", completed.stderr)
        self.assertIn("变更状态：没有架构变化", completed.stdout)
        self.assertIn("没有架构变化。", completed.stdout)
        self.assertIn("新增显式交接（0）", completed.stdout)
        self.assertIn("移除显式交接（0）", completed.stdout)

    def test_cli_compare_alias_runs_comparison(self):
        agents = [{"name": "planner", "role": "Plan work."}]
        with TemporaryDirectory(prefix="architecture-compare-alias-") as directory:
            root = Path(directory)
            before_path = root / "before.json"
            after_path = root / "after.json"
            _write_config(before_path, agents)
            _write_config(after_path, agents)

            completed = self.run_cli(
                "--before", before_path, "--after", after_path, command="compare"
            )

        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual("", completed.stderr)
        self.assertIn("没有架构变化", completed.stdout)

    def test_cli_uses_comparison_label_for_unrecognized_arguments(self):
        completed = self.run_cli("--before", "before.json", "--after", "after.json", "--unknown")

        self.assertEqual(2, completed.returncode)
        self.assertIn("架构比较失败：命令行参数无效", completed.stderr)
        self.assertNotIn("架构导出失败", completed.stderr)

    def test_cli_compare_alias_uses_comparison_label_for_unrecognized_arguments(self):
        completed = self.run_cli(
            "--before", "before.json", "--after", "after.json", "--unknown",
            command="compare",
        )

        self.assertEqual(2, completed.returncode)
        self.assertIn("架构比较失败：命令行参数无效", completed.stderr)
        self.assertNotIn("架构导出失败", completed.stderr)

    def test_cli_refuses_markdown_output_overwriting_either_input_or_alias(self):
        with TemporaryDirectory(prefix="architecture-compare-overwrite-") as directory:
            root = Path(directory)
            before_path = root / "before.json"
            after_path = root / "after.json"
            _write_config(before_path, [{"name": "planner", "role": "Plan work."}])
            _write_config(after_path, [{"name": "planner", "role": "Review work."}])
            original_bytes = {
                source: source.read_bytes() for source in (before_path, after_path)
            }

            for source in (before_path, after_path):
                for alias_kind in ("direct", "symlink", "hardlink"):
                    with self.subTest(source=source.name, alias=alias_kind):
                        output = source
                        if alias_kind != "direct":
                            output = root / f"{source.stem}-{alias_kind}.json"
                            try:
                                if alias_kind == "symlink":
                                    output.symlink_to(source)
                                else:
                                    output.hardlink_to(source)
                            except (OSError, NotImplementedError, AttributeError):
                                continue

                        completed = self.run_cli(
                            "--before", before_path,
                            "--after", after_path,
                            "--markdown-output", output,
                        )

                        self.assertEqual(2, completed.returncode)
                        self.assertEqual("", completed.stdout)
                        self.assertIn(
                            "架构比较失败：Markdown 输出文件不能覆盖输入配置。",
                            completed.stderr,
                        )
                        self.assertNotIn("Traceback", completed.stderr)
                        for input_path, expected in original_bytes.items():
                            self.assertEqual(expected, input_path.read_bytes())
                        self.assertEqual(original_bytes[source], output.read_bytes())


if __name__ == "__main__":
    unittest.main()
