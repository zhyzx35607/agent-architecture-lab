import unittest

from agent_architecture_lab.module_diff import (
    compare_module_maps,
    export_module_diff_markdown,
)


class ModuleDiffTests(unittest.TestCase):
    def test_compares_nodes_paths_and_directed_edges(self):
        before = {
            "nodes": [
                {"id": "pkg.alpha", "path": "src/pkg/alpha.py"},
                {"id": "pkg.beta", "path": "src/pkg/beta.py"},
                {"id": "pkg.old", "path": "src/pkg/old.py"},
            ],
            "edges": [
                {"source": "pkg.alpha", "target": "pkg.beta", "line": 2},
                {"source": "pkg.beta", "target": "pkg.alpha", "line": 7},
                {"source": "pkg.old", "target": "pkg.alpha", "line": 4},
            ],
        }
        after = {
            "nodes": [
                {"id": "pkg.alpha", "path": "src/new_pkg/alpha.py"},
                {"id": "pkg.beta", "path": "src/pkg/beta.py"},
                {"id": "pkg.new", "path": "src/pkg/new.py"},
            ],
            "edges": [
                {"source": "pkg.alpha", "target": "pkg.beta", "line": 12},
                {"source": "pkg.beta", "target": "pkg.alpha", "line": 1},
                {"source": "pkg.beta", "target": "pkg.new", "line": 5},
            ],
        }

        report = compare_module_maps(before, after, "main", "feature")

        self.assertEqual(report["before_label"], "main")
        self.assertEqual(report["after_label"], "feature")
        self.assertEqual(report["added_nodes"], [
            {"id": "pkg.new", "path": "src/pkg/new.py"},
        ])
        self.assertEqual(report["deleted_nodes"], [
            {"id": "pkg.old", "path": "src/pkg/old.py"},
        ])
        self.assertEqual(report["changed_modules"], [{
            "id": "pkg.alpha",
            "before_path": "src/pkg/alpha.py",
            "after_path": "src/new_pkg/alpha.py",
        }])
        self.assertEqual(report["added_edges"], [
            {"source": "pkg.beta", "target": "pkg.new"},
        ])
        self.assertEqual(report["deleted_edges"], [
            {"source": "pkg.old", "target": "pkg.alpha"},
        ])

        affected = {module["id"]: module for module in report["affected_modules"]}
        self.assertEqual(affected["pkg.alpha"]["before_path"], "src/pkg/alpha.py")
        self.assertEqual(affected["pkg.alpha"]["after_path"], "src/new_pkg/alpha.py")
        self.assertEqual(affected["pkg.old"]["before_path"], "src/pkg/old.py")
        self.assertIsNone(affected["pkg.old"]["after_path"])
        self.assertEqual(affected["pkg.new"]["before_path"], None)
        self.assertEqual(affected["pkg.new"]["after_path"], "src/pkg/new.py")
        self.assertIn(
            {"kind": "edge_added", "source": "pkg.beta", "target": "pkg.new"},
            affected["pkg.beta"]["changes"],
        )
        self.assertIn(
            {"kind": "edge_added", "source": "pkg.beta", "target": "pkg.new"},
            affected["pkg.new"]["changes"],
        )

    def test_line_number_changes_do_not_change_dependency_edges(self):
        before = {
            "nodes": [{"id": "a", "path": "a.py"}, {"id": "b", "path": "b.py"}],
            "edges": [{"source": "a", "target": "b", "line": 1}],
        }
        after = {
            "nodes": list(reversed(before["nodes"])),
            "edges": [{"source": "a", "target": "b", "line": 40}],
        }

        report = compare_module_maps(before, after, "before", "after")

        self.assertEqual(report["added_edges"], [])
        self.assertEqual(report["deleted_edges"], [])
        self.assertEqual(report["affected_modules"], [])

    def test_input_order_does_not_change_report(self):
        before_nodes = [
            {"id": "z", "path": "z.py"},
            {"id": "a", "path": "a.py"},
        ]
        after_nodes = [
            {"id": "c", "path": "c.py"},
            {"id": "a", "path": "renamed.py"},
        ]
        before_edges = [
            {"source": "z", "target": "a"},
            {"source": "a", "target": "z"},
        ]
        after_edges = [
            {"source": "a", "target": "c"},
            {"source": "a", "target": "c"},
        ]

        first = compare_module_maps(
            {"nodes": before_nodes, "edges": before_edges},
            {"nodes": after_nodes, "edges": after_edges},
            "before", "after",
        )
        second = compare_module_maps(
            {"nodes": list(reversed(before_nodes)), "edges": list(reversed(before_edges))},
            {"nodes": list(reversed(after_nodes)), "edges": list(reversed(after_edges))},
            "before", "after",
        )

        self.assertEqual(first, second)

    def test_markdown_explains_empty_diff_in_simplified_chinese(self):
        report = compare_module_maps(
            {"nodes": [], "edges": []}, {"nodes": [], "edges": []}, "基线", "当前版本"
        )

        markdown = export_module_diff_markdown(report)

        self.assertIn("# 模块差异报告", markdown)
        self.assertIn("`基线` → `当前版本`", markdown)
        self.assertIn("两个版本之间没有模块或依赖差异。", markdown)
        self.assertTrue(markdown.endswith("\n"))

    def test_markdown_code_spans_use_a_longer_delimiter_than_embedded_ticks(self):
        report = compare_module_maps(
            {"nodes": [], "edges": []},
            {"nodes": [{"id": "module", "path": "src/a``b.py"}], "edges": []},
            "before", "after",
        )

        markdown = export_module_diff_markdown(report)

        self.assertIn("```src/a``b.py```", markdown)

    def test_markdown_preserves_paths_and_explicit_edge_direction(self):
        report = compare_module_maps(
            {
                "nodes": [{"id": "入口", "path": "src/入口.py"},
                          {"id": "数据", "path": "src/数据.py"}],
                "edges": [{"source": "入口", "target": "数据"}],
            },
            {
                "nodes": [{"id": "入口", "path": "app/入口.py"},
                          {"id": "数据", "path": "src/数据.py"}],
                "edges": [{"source": "数据", "target": "入口"}],
            },
            "main", "feature",
        )

        markdown = export_module_diff_markdown(report)

        self.assertIn("`入口`：`src/入口.py` → `app/入口.py`", markdown)
        self.assertIn("`数据` → `入口`", markdown)
        self.assertIn("`入口` → `数据`", markdown)

    def test_rejects_invalid_maps_and_unknown_edge_endpoints(self):
        invalid_maps = [
            ([], {"nodes": [], "edges": []}),
            ({"nodes": []}, {"nodes": [], "edges": []}),
            ({"edges": []}, {"nodes": [], "edges": []}),
            ({"nodes": {}, "edges": []}, {"nodes": [], "edges": []}),
            ({"nodes": [{"id": "a", "path": "a.py"},
                         {"id": "a", "path": "again.py"}], "edges": []},
             {"nodes": [], "edges": []}),
            ({"nodes": [{"id": "a", "path": "a.py"}],
              "edges": [{"source": "a", "target": "missing"}]},
             {"nodes": [], "edges": []}),
        ]

        for before, after in invalid_maps:
            with self.subTest(before=before):
                with self.assertRaises(ValueError):
                    compare_module_maps(before, after, "before", "after")


if __name__ == "__main__":
    unittest.main()
