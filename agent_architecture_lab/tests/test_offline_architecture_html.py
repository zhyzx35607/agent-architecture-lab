import html.parser
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from agent_architecture_lab.architecture_diagram import (
    load_architecture,
    render_architecture_html,
)

ROOT = Path(__file__).resolve().parents[2]
ROOT_PRIVATE_METADATA = "PRIVATE_HTML_ROOT_SENTINEL_58291"
AGENT_PRIVATE_METADATA = "PRIVATE_HTML_AGENT_SENTINEL_69302"
MISSING_ROLE_TEXT = "配置未提供职责说明。"


class _TagCollector(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.start_tags = []
        self.visible_text = []
        self._ignore_text = False

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.start_tags.append((tag, dict(attrs)))
        if tag in ("script", "style"):
            self._ignore_text = True

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._ignore_text = False

    def handle_data(self, data):
        if not self._ignore_text:
            self.visible_text.append(data)


def embedded_agents(document):
    opening_tag = '<script type="application/json" id="architecture-data">'
    start = document.index(opening_tag) + len(opening_tag)
    end = document.index("</script>", start)
    return json.loads(document[start:end])


def architecture_config():
    return {
        "credentials": {"api_key": ROOT_PRIVATE_METADATA},
        "report": {"tool_result": ROOT_PRIVATE_METADATA},
        "agents": [
            {
                "name": "规划者",
                "role": "制定计划",
                "can_handoff_to": ["审核者"],
                "description": AGENT_PRIVATE_METADATA,
                "private": {"messages": [AGENT_PRIVATE_METADATA]},
            },
            {
                "name": "审核者",
                "role": "检查结果",
                "can_handoff_to": ["发布者"],
            },
            {"name": "发布者", "role": "发布结论"},
        ],
    }


class OfflineArchitectureHtmlTests(unittest.TestCase):
    def test_renderer_keeps_chinese_and_explicit_handoff_direction(self):
        document = render_architecture_html(architecture_config()["agents"])

        self.assertIn("规划者", document)
        self.assertIn("制定计划", document)
        self.assertIn("审核者", document)
        self.assertIn("发布者", document)
        self.assertIn("上游", document)
        self.assertIn("下游", document)
        self.assertEqual(
            [
                {
                    "name": "规划者",
                    "role": "制定计划",
                    "can_handoff_to": ["审核者"],
                },
                {
                    "name": "审核者",
                    "role": "检查结果",
                    "can_handoff_to": ["发布者"],
                },
                {"name": "发布者", "role": "发布结论", "can_handoff_to": []},
            ],
            embedded_agents(document),
        )
        self.assertNotIn(AGENT_PRIVATE_METADATA, document)

    def test_renderer_has_a_chinese_empty_selection_state(self):
        document = render_architecture_html([
            {"name": "归档助手", "role": "独立归档，不交接给其他角色"},
        ])

        self.assertTrue(document.strip())
        self.assertIn("尚未选择角色", document)
        self.assertEqual([], embedded_agents(document)[0]["can_handoff_to"])

    def test_renderer_includes_chinese_search_controls_for_any_graph(self):
        for agents in (architecture_config()["agents"], []):
            with self.subTest(agent_count=len(agents)):
                document = render_architecture_html(agents)
                parsed = _TagCollector()
                parsed.feed(document)
                elements = {
                    attributes["id"]: (tag, attributes)
                    for tag, attributes in parsed.start_tags
                    if "id" in attributes
                }

                search_tag, search = elements["role-search"]
                self.assertEqual("input", search_tag)
                self.assertEqual("search", search.get("type"))
                self.assertRegex(search.get("placeholder", ""), r"[\u4e00-\u9fff]")
                self.assertTrue(any(
                    tag == "label" and attributes.get("for") == "role-search"
                    for tag, attributes in parsed.start_tags
                ))
                self.assertIn("search-count", elements)
                self.assertIn("search-results", elements)
                clear_tag, clear = elements["clear-search"]
                self.assertEqual("button", clear_tag)
                self.assertEqual("button", clear.get("type"))
                visible_text = " ".join(parsed.visible_text)
                for text in ("搜索", "名称", "职责", "清除"):
                    self.assertIn(text, visible_text)

    def test_renderer_accepts_empty_graph_without_synthesizing_roles(self):
        document = render_architecture_html([])

        self.assertEqual([], embedded_agents(document))
        self.assertIn("尚未选择角色", document)

    def test_renderer_normalizes_missing_roles_and_includes_chinese_fallback(self):
        for agent in (
            {"name": "缺省职责助手"},
            {"name": "空职责助手", "role": ""},
            {"name": "空白职责助手", "role": " \t"},
        ):
            with self.subTest(agent=agent["name"]):
                document = render_architecture_html([agent])

                self.assertEqual(
                    [{
                        "name": agent["name"],
                        "role": "",
                        "can_handoff_to": [],
                    }],
                    embedded_agents(document),
                )
                self.assertIn(MISSING_ROLE_TEXT, document)

    def test_renderer_rejects_non_string_roles_without_echoing_private_values(self):
        for role in (None, 0, False, [], {"private": AGENT_PRIVATE_METADATA}):
            with self.subTest(role_type=type(role).__name__):
                with self.assertRaises(ValueError) as raised:
                    render_architecture_html([{"name": "测试者", "role": role}])

                self.assertNotIn(AGENT_PRIVATE_METADATA, str(raised.exception))

    def test_renderer_escapes_hostile_text_and_uses_no_external_resources(self):
        hostile_text = "</script><img src=x onerror=alert(1)>&\"'\\\t\n[]{}().*+?^$|\u2028\u2029😀"
        for field in ("name", "role"):
            with self.subTest(field=field):
                agent = {"name": "测试者", "role": "展示普通文本"}
                agent[field] = hostile_text
                document = render_architecture_html([agent])
                parsed = _TagCollector()
                parsed.feed(document)

                self.assertNotIn(hostile_text, document)
                self.assertNotIn("<img", document.lower())
                self.assertNotIn("img", parsed.tags)
                self.assertNotIn(
                    "onerror",
                    {
                        attribute
                        for _, attributes in parsed.start_tags
                        for attribute in attributes
                    },
                )
                self.assertEqual(hostile_text, embedded_agents(document)[0][field])
                resources = [
                    (tag, attribute, value)
                    for tag, attributes in parsed.start_tags
                    for attribute in ("src", "href")
                    if (value := attributes.get(attribute))
                ]
                self.assertEqual([], resources)

    def test_role_text_does_not_imply_handoff_edges(self):
        document = render_architecture_html([
            {
                "name": "分析者",
                "role": "把结果交给审核者，并转交发布者",
            },
            {
                "name": "审核者",
                "role": "等待分析者提交后检查并交给发布者",
            },
            {
                "name": "发布者",
                "role": "接收审核者的发布请求",
            },
        ])

        self.assertEqual(
            [[], [], []],
            [agent["can_handoff_to"] for agent in embedded_agents(document)],
        )


class OfflineArchitectureHtmlCliTests(unittest.TestCase):
    def run_export(self, source, output):
        arguments = [
            sys.executable,
            "-m",
            "agent_architecture_lab.agent_comparison",
            "export-architecture",
            "--config",
            str(source),
            "--format",
            "html",
            "--output",
            str(output),
        ]
        environment = os.environ.copy()
        environment.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
        environment["PYTHONPATH"] = os.pathsep.join(
            path for path in (str(ROOT), environment.get("PYTHONPATH", "")) if path
        )
        return subprocess.run(
            arguments,
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def test_cli_export_html_writes_offline_utf8_document(self):
        with TemporaryDirectory(
            prefix="architecture-html-cli-", dir=os.environ.get("TMPDIR")
        ) as directory:
            root = Path(directory)
            source = root / "架构.json"
            source.write_text(
                json.dumps(architecture_config(), ensure_ascii=False),
                encoding="utf-8",
            )
            output = root / "导出" / "架构.html"

            completed = self.run_export(source, output)

            self.assertEqual(0, completed.returncode, completed.stderr)
            self.assertTrue(output.is_file())
            exported = output.read_bytes()
            self.assertNotIn(b"\r", exported)
            self.assertEqual(
                render_architecture_html(load_architecture(source)).encode("utf-8"),
                exported,
            )
            for private_value in (ROOT_PRIVATE_METADATA, AGENT_PRIVATE_METADATA):
                self.assertNotIn(private_value.encode("utf-8"), exported)
                self.assertNotIn(private_value, completed.stdout)
                self.assertNotIn(private_value, completed.stderr)
            parsed = _TagCollector()
            parsed.feed(exported.decode("utf-8"))
            resources = [
                (tag, attribute, value)
                for tag, attributes in parsed.start_tags
                for attribute in ("src", "href")
                if (value := attributes.get(attribute))
            ]
            self.assertEqual([], resources)

    def test_cli_html_accepts_missing_and_blank_roles_without_exporting_metadata(self):
        configuration = architecture_config()
        del configuration["agents"][0]["role"]
        configuration["agents"][1]["role"] = " \t"
        with TemporaryDirectory(
            prefix="architecture-html-missing-role-", dir=os.environ.get("TMPDIR")
        ) as directory:
            root = Path(directory)
            source = root / "缺职责.json"
            source.write_text(
                json.dumps(configuration, ensure_ascii=False), encoding="utf-8"
            )
            output = root / "导出" / "缺职责.html"

            completed = self.run_export(source, output)

            self.assertEqual(0, completed.returncode, completed.stderr)
            self.assertTrue(output.is_file())
            document = output.read_text(encoding="utf-8")
            self.assertEqual(
                [
                    {
                        "name": "规划者",
                        "role": "",
                        "can_handoff_to": ["审核者"],
                    },
                    {
                        "name": "审核者",
                        "role": "",
                        "can_handoff_to": ["发布者"],
                    },
                    {"name": "发布者", "role": "发布结论", "can_handoff_to": []},
                ],
                embedded_agents(document),
            )
            self.assertIn(MISSING_ROLE_TEXT, document)
            for private_value in (ROOT_PRIVATE_METADATA, AGENT_PRIVATE_METADATA):
                self.assertNotIn(private_value, document)
                self.assertNotIn(private_value, completed.stdout)
                self.assertNotIn(private_value, completed.stderr)

    def test_cli_html_rejects_non_string_roles_and_preserves_existing_output(self):
        with TemporaryDirectory(
            prefix="architecture-html-invalid-role-", dir=os.environ.get("TMPDIR")
        ) as directory:
            root = Path(directory)
            source = root / "无效职责.json"
            output = root / "架构.html"
            prior_output = b"EXISTING_HTML_OUTPUT_70413\n"
            for role in (None, 0, False, [], {"private": AGENT_PRIVATE_METADATA}):
                with self.subTest(role_type=type(role).__name__):
                    configuration = architecture_config()
                    configuration["agents"][0]["role"] = role
                    source.write_text(
                        json.dumps(configuration, ensure_ascii=False), encoding="utf-8"
                    )
                    output.write_bytes(prior_output)

                    completed = self.run_export(source, output)

                    self.assertNotEqual(0, completed.returncode)
                    self.assertEqual("", completed.stdout)
                    self.assertEqual(prior_output, output.read_bytes())
                    self.assertNotIn("Traceback", completed.stderr)
                    for private_value in (ROOT_PRIVATE_METADATA, AGENT_PRIVATE_METADATA):
                        self.assertNotIn(private_value, completed.stderr)


if __name__ == "__main__":
    unittest.main()
