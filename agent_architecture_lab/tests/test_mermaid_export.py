import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from agent_architecture_lab.agent_comparison.core import export_mermaid

ROOT = Path(__file__).resolve().parents[2]


class MermaidExportTests(unittest.TestCase):
    def test_direct_module_map_and_report_preserve_nodes_and_edges(self):
        module_map = {
            "nodes": [
                {"id": "zeta", "path": "src/zeta.py"},
                {"id": "alpha", "path": "src/alpha.py"},
            ],
            "edges": [
                {"source": "zeta", "target": "alpha", "line": 9},
                {"source": "alpha", "target": "zeta", "line": 2},
            ],
            "skipped": [],
        }

        expected = (
            'flowchart TD\n'
            '    subgraph module_group_alpha["alpha"]\n'
            '        module_0["alpha<br/>src/alpha.py"]\n'
            '    end\n'
            '    subgraph module_group_zeta["zeta"]\n'
            '        module_1["zeta<br/>src/zeta.py"]\n'
            '    end\n'
            '    module_0 --> module_1\n'
            '    module_1 --> module_0\n'
        )

        self.assertEqual(export_mermaid(module_map), expected)
        self.assertEqual(export_mermaid({"module_map": module_map}), expected)

    def test_top_level_prefixes_group_nested_modules_before_edges(self):
        module_map = {
            "nodes": [
                {"id": "tools.cli", "path": "tools/cli.py"},
                {"id": "app.zeta", "path": "src/app/zeta.py"},
                {"id": "app.alpha", "path": "src/app/alpha.py"},
                {"id": "tools", "path": "tools/__init__.py"},
            ],
            "edges": [
                {"source": "app.zeta", "target": "tools.cli", "line": 8},
                {"source": "tools.cli", "target": "app.alpha", "line": 4},
            ],
        }

        expected = (
            "flowchart TD\n"
            '    subgraph module_group_app["app"]\n'
            '        module_0["app.alpha<br/>src/app/alpha.py"]\n'
            '        module_1["app.zeta<br/>src/app/zeta.py"]\n'
            "    end\n"
            '    subgraph module_group_tools["tools"]\n'
            '        module_2["tools<br/>tools/__init__.py"]\n'
            '        module_3["tools.cli<br/>tools/cli.py"]\n'
            "    end\n"
            "    module_1 --> module_3\n"
            "    module_3 --> module_0\n"
        )

        self.assertEqual(expected, export_mermaid(module_map))

    def test_top_level_prefixes_keep_hyphens_and_remain_distinct(self):
        module_map = {
            "nodes": [
                {"id": "api-v1.routes", "path": "api-v1/routes.py"},
                {"id": "api-v2.routes", "path": "api-v2/routes.py"},
                {"id": "01-stategraph-agent.main", "path": "main.py"},
            ],
            "edges": [],
        }

        graph = export_mermaid(module_map)

        self.assertIn('subgraph module_group__01_stategraph_agent["01-stategraph-agent"]', graph)
        self.assertIn('subgraph module_group_api_v1["api-v1"]', graph)
        self.assertIn('subgraph module_group_api_v2["api-v2"]', graph)
        self.assertEqual(graph.count("    end\n"), 3)

    def test_ids_and_output_are_stable_when_input_order_changes(self):
        nodes = [
            {"id": "pkg.z", "path": "pkg/z.py"},
            {"id": "pkg.a", "path": "pkg/a.py"},
        ]
        edges = [
            {"source": "pkg.z", "target": "pkg.a", "line": 8},
            {"source": "pkg.a", "target": "pkg.z", "line": 3},
        ]
        first = {"nodes": nodes, "edges": edges}
        second = {"nodes": list(reversed(nodes)), "edges": list(reversed(edges))}

        self.assertEqual(export_mermaid(first), export_mermaid(second))

    def test_label_special_characters_are_escaped_and_newlines_normalized(self):
        module_map = {
            "nodes": [{
                "id": 'pkg<&>"\\name\npart',
                "path": 'src/a&b<"x">\r\nmodule.py',
            }],
            "edges": [],
        }

        self.assertEqual(
            export_mermaid(module_map),
            'flowchart TD\n'
            '    subgraph module_group_pkg_____name_part["pkg&lt;&amp;&gt;&quot;\\name part"]\n'
            '        module_0["pkg&lt;&amp;&gt;&quot;\\name part<br/>'
            'src/a&amp;b&lt;&quot;x&quot;&gt; module.py"]\n'
            '    end\n',
        )

    def test_empty_module_map_exports_flowchart_header(self):
        self.assertEqual(
            export_mermaid({"nodes": [], "edges": []}),
            "flowchart TD\n"
            "    %% 未发现可绘制的 Python 模块依赖关系\n",
        )

    def test_absent_module_maps_export_flowchart_header(self):
        for report in ({}, {"id": "no-module-map"}, {"module_map": None}):
            with self.subTest(report=report):
                self.assertEqual(
                    "flowchart TD\n"
                    "    %% 未发现可绘制的 Python 模块依赖关系\n",
                    export_mermaid(report),
                )

    def test_edge_line_is_optional(self):
        module_map = {
            "nodes": [{"id": "alpha", "path": "alpha.py"}],
            "edges": [{"source": "alpha", "target": "alpha"}],
        }

        self.assertEqual(
            'flowchart TD\n'
            '    subgraph module_group_alpha["alpha"]\n'
            '        module_0["alpha<br/>alpha.py"]\n'
            '    end\n'
            '    module_0 --> module_0\n',
            export_mermaid(module_map),
        )

    def test_invalid_module_maps_are_rejected(self):
        nodes = [{"id": "alpha", "path": "alpha.py"}]
        cases = [
            ("non-object input", [], "Expected a comparison report or module map"),
            ("non-object map", {"module_map": []}, "module_map must be an object"),
            ("invalid nodes", {"nodes": {}}, "nodes and edges must be lists"),
            ("invalid edges", {"edges": None}, "nodes and edges must be lists"),
            ("non-object node", {"nodes": [None]}, "string id and path"),
            ("missing node id", {"nodes": [{"path": "alpha.py"}]}, "string id and path"),
            ("missing node path", {"nodes": [{"id": "alpha"}]}, "string id and path"),
            ("non-string node id", {"nodes": [{"id": 1, "path": "alpha.py"}]},
             "string id and path"),
            ("non-string node path", {"nodes": [{"id": "alpha", "path": None}]},
             "string id and path"),
            ("duplicate id", {"nodes": nodes + [{"id": "alpha", "path": "other.py"}]},
             "duplicate module id"),
            ("non-object edge", {"nodes": nodes, "edges": [None]},
             "string source and target"),
            ("missing edge source", {"nodes": nodes, "edges": [{"target": "alpha"}]},
             "string source and target"),
            ("missing edge target", {"nodes": nodes, "edges": [{"source": "alpha"}]},
             "string source and target"),
            ("non-string edge source", {"nodes": nodes, "edges": [
                {"source": 1, "target": "alpha"}]}, "string source and target"),
            ("non-string edge target", {"nodes": nodes, "edges": [
                {"source": "alpha", "target": None}]}, "string source and target"),
            ("unknown source", {"nodes": nodes, "edges": [
                {"source": "missing", "target": "alpha"}]}, "unknown node"),
            ("unknown target", {"nodes": nodes, "edges": [
                {"source": "alpha", "target": "missing"}]}, "unknown node"),
        ]
        for line in (True, False, 1.5, "1", None):
            cases.append((f"invalid line {line!r}", {"nodes": nodes, "edges": [
                {"source": "alpha", "target": "alpha", "line": line}]},
                "line must be an integer"))

        for name, module_map, error in cases:
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, error):
                    export_mermaid(module_map)


class MermaidExportCliTests(unittest.TestCase):
    def test_cli_exports_utf8_lf_with_unicode_paths_and_crlf_sources(self):
        with TemporaryDirectory(prefix="mermaid-cli-", dir=os.environ.get("TMPDIR")) as directory:
            project = Path(directory) / "中文项目"
            package = project / "src" / "app"
            package.mkdir(parents=True)
            (package / "main.py").write_bytes("from .价格 import PRICE\r\n".encode("utf-8"))
            (package / "价格.py").write_bytes("PRICE = 10\r\n".encode("utf-8"))
            (package / "价格&税.py").write_bytes("TAX = 2\r\n".encode("utf-8"))
            output = Path(directory) / "导出结果" / "模块关系.mmd"
            environment = os.environ.copy()
            environment.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})

            completed = subprocess.run(
                [sys.executable, "-m", "agent_architecture_lab.agent_comparison", "run",
                 "--task", "检查中文模块关系", "--personas", "architecture_mapper", "code_scout",
                 "--workspace", str(project), "--output-dir", str(Path(directory) / "比较报告"),
                 "--mermaid-output", str(output), "--json"],
                cwd=ROOT, env=environment, capture_output=True, text=True,
                encoding="utf-8", timeout=45,
            )

            self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
            report = json.loads(completed.stdout)
            self.assertEqual("检查中文模块关系", report["task"])
            expected = (
                "flowchart TD\n"
                '    subgraph module_group_app["app"]\n'
                '        module_0["app.main<br/>src/app/main.py"]\n'
                '        module_1["app.价格<br/>src/app/价格.py"]\n'
                '        module_2["app.价格&amp;税<br/>src/app/价格&amp;税.py"]\n'
                "    end\n"
                "    module_0 --> module_1\n"
            ).encode("utf-8")
            self.assertEqual(expected, output.read_bytes())
            self.assertEqual(expected, export_mermaid(report).encode("utf-8"))
            self.assertNotIn(b"\r", output.read_bytes())


if __name__ == "__main__":
    unittest.main()
