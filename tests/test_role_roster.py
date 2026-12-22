import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory

from agent_architecture_lab.agent_comparison.__main__ import main
from agent_architecture_lab.role_roster import (
    load_role_roster,
    parse_role_responsibilities,
    render_role_roster_markdown,
)


SECRET = "ROLE_ROSTER_PRIVATE_SENTINEL_57291"


def architecture_configuration():
    return {
        "api_key": SECRET,
        "messages": [{"content": SECRET}],
        "agents": [
            {
                "name": "规划者",
                "role": "制定计划\n协调 <团队> & 全局",
                "can_handoff_to": ["审核者"],
                "credentials": {"token": SECRET},
            },
            {"name": "审核者", "role": " "},
        ],
    }


def invoke_cli(*arguments):
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        return_code = main(list(arguments))
    return return_code, stdout.getvalue(), stderr.getvalue()


class RoleRosterApiTests(unittest.TestCase):
    def test_loader_projects_public_fields_and_preserves_unicode(self):
        configuration = architecture_configuration()
        with TemporaryDirectory(
            prefix="role-roster-load-", dir=os.environ.get("TMPDIR")
        ) as directory:
            source = Path(directory) / "架构.json"
            source.write_text(
                json.dumps(configuration, ensure_ascii=False), encoding="utf-8"
            )

            loaded = load_role_roster(source)

        self.assertEqual(
            loaded,
            [
                {
                    "name": "规划者",
                    "role": "制定计划\n协调 <团队> & 全局",
                    "can_handoff_to": ["审核者"],
                },
                {"name": "审核者", "role": "", "can_handoff_to": []},
            ],
        )
        self.assertNotIn(SECRET, repr(loaded))

    def test_parse_responsibilities_uses_placeholder_for_missing_or_blank_role(self):
        agents = [
            {"name": "规划者", "role": "制定计划"},
            {"name": "审核者"},
            {"name": "记录者", "role": "\t\n"},
        ]

        self.assertEqual(
            parse_role_responsibilities(agents),
            [
                {"name": "规划者", "responsibility": "制定计划"},
                {"name": "审核者", "responsibility": "未提供职责"},
                {"name": "记录者", "responsibility": "未提供职责"},
            ],
        )

    def test_renderer_emits_escaped_two_column_table_in_input_order(self):
        agents = architecture_configuration()["agents"]

        markdown = render_role_roster_markdown(agents)
        lines = markdown.splitlines()

        self.assertIn("| 角色名称 | 职责 |", lines)
        self.assertIn("| --- | --- |", lines)
        self.assertIn(
            "| 规划者 | 制定计划 协调 &lt;团队&gt; &amp; 全局 |", markdown
        )
        self.assertIn("| 审核者 | 未提供职责 |", markdown)
        self.assertLess(
            markdown.index("| 规划者 |"), markdown.index("| 审核者 |")
        )
        self.assertNotIn(SECRET, markdown)
        self.assertNotIn("制定计划\n协调", markdown)

    def test_loader_rejects_invalid_handoff_without_echoing_configuration_values(self):
        configuration = {
            "private_token": SECRET,
            "agents": [
                {
                    "name": "规划者",
                    "role": "制定计划",
                    "can_handoff_to": [SECRET],
                }
            ],
        }
        with TemporaryDirectory(
            prefix="role-roster-invalid-", dir=os.environ.get("TMPDIR")
        ) as directory:
            source = Path(directory) / "invalid.json"
            source.write_text(
                json.dumps(configuration, ensure_ascii=False), encoding="utf-8"
            )

            with self.assertRaises(ValueError) as raised:
                load_role_roster(source)

        self.assertNotIn(SECRET, str(raised.exception))


class RoleRosterCliTests(unittest.TestCase):
    def test_cli_writes_markdown_to_stdout_by_default(self):
        configuration = architecture_configuration()
        with TemporaryDirectory(
            prefix="role-roster-cli-", dir=os.environ.get("TMPDIR")
        ) as directory:
            source = Path(directory) / "架构.json"
            source.write_text(
                json.dumps(configuration, ensure_ascii=False), encoding="utf-8"
            )
            expected = render_role_roster_markdown(load_role_roster(source))

            return_code, stdout, stderr = invoke_cli(
                "export-role-roster", "--config", str(source)
            )

        self.assertEqual(return_code, 0, stderr)
        self.assertEqual(stdout, expected)
        self.assertNotIn(SECRET, stdout + stderr)

    def test_cli_writes_utf8_output_and_creates_parent_directories(self):
        configuration = architecture_configuration()
        with TemporaryDirectory(
            prefix="role-roster-cli-output-", dir=os.environ.get("TMPDIR")
        ) as directory:
            root = Path(directory)
            source = root / "架构.json"
            source.write_text(
                json.dumps(configuration, ensure_ascii=False), encoding="utf-8"
            )
            output = root / "nested" / "角色职责.md"

            return_code, stdout, stderr = invoke_cli(
                "export-role-roster",
                "--config",
                str(source),
                "--output",
                str(output),
            )

            self.assertEqual(return_code, 0, stderr)
            self.assertTrue(output.is_file())
            self.assertEqual(
                output.read_text(encoding="utf-8"),
                render_role_roster_markdown(load_role_roster(source)),
            )
            self.assertNotIn(SECRET, stdout + stderr)

    def test_cli_rejects_output_path_that_aliases_configuration(self):
        configuration = architecture_configuration()
        with TemporaryDirectory(
            prefix="role-roster-cli-alias-", dir=os.environ.get("TMPDIR")
        ) as directory:
            source = Path(directory) / "架构.json"
            source.write_text(
                json.dumps(configuration, ensure_ascii=False), encoding="utf-8"
            )
            original = source.read_bytes()

            return_code, stdout, stderr = invoke_cli(
                "export-role-roster",
                "--config",
                str(source),
                "--output",
                str(source),
            )

            self.assertEqual(return_code, 2)
            self.assertEqual(source.read_bytes(), original)
            self.assertNotIn(SECRET, stdout + stderr)

    def test_cli_reports_invalid_configuration_without_echoing_sensitive_input(self):
        configuration = {
            "private_token": SECRET,
            "agents": [
                {
                    "name": "规划者",
                    "role": "制定计划",
                    "can_handoff_to": [SECRET],
                }
            ],
        }
        with TemporaryDirectory(
            prefix="role-roster-cli-invalid-", dir=os.environ.get("TMPDIR")
        ) as directory:
            source = Path(directory) / "invalid.json"
            source.write_text(
                json.dumps(configuration, ensure_ascii=False), encoding="utf-8"
            )

            return_code, stdout, stderr = invoke_cli(
                "export-role-roster", "--config", str(source)
            )

        self.assertEqual(return_code, 2)
        self.assertNotIn(SECRET, stdout + stderr)


if __name__ == "__main__":
    unittest.main()
