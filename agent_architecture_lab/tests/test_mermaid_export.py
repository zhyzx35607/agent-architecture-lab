import unittest

from agent_architecture_lab.agent_comparison.core import export_mermaid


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
            '    module_0["alpha<br/>src/alpha.py"]\n'
            '    module_1["zeta<br/>src/zeta.py"]\n'
            '    module_0 --> module_1\n'
            '    module_1 --> module_0\n'
        )

        self.assertEqual(export_mermaid(module_map), expected)
        self.assertEqual(export_mermaid({"module_map": module_map}), expected)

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
            '    module_0["pkg&lt;&amp;&gt;&quot;\\name part<br/>'
            'src/a&amp;b&lt;&quot;x&quot;&gt; module.py"]\n',
        )

    def test_empty_module_map_exports_flowchart_header(self):
        self.assertEqual(export_mermaid({"nodes": [], "edges": []}), "flowchart TD\n")


if __name__ == "__main__":
    unittest.main()
