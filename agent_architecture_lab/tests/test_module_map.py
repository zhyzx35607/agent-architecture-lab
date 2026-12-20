import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_architecture_lab.module_map import (
    analyze_modules,
    export_dependency_cycle_markdown,
    find_dependency_cycle_groups,
    find_dependency_cycles,
    find_dependency_path,
    rank_coupling_hotspots,
)


class ModuleMapTests(unittest.TestCase):
    def test_find_dependency_path_returns_stable_shortest_path_and_count(self):
        module_map = {
            "nodes": [{"id": module_id, "path": f"{module_id}.py"}
                      for module_id in ["start", "z", "b", "end"]],
            "edges": [
                {"source": "start", "target": "z", "line": 1},
                {"source": "z", "target": "end", "line": 1},
                {"source": "start", "target": "b", "line": 1},
                {"source": "b", "target": "end", "line": 1},
                {"source": "start", "target": "b", "line": 2},
                {"source": "b", "target": "start", "line": 1},
                {"source": "end", "target": "end", "line": 1},
            ],
        }

        self.assertEqual(find_dependency_path(module_map, "start", "end"), {
            "status": "found",
            "path": ["start", "b", "end"],
            "shortest_paths": 2,
        })

    def test_find_dependency_path_reports_missing_and_unreachable_modules(self):
        module_map = {
            "nodes": [
                {"id": "a", "path": "a.py"},
                {"id": "b", "path": "b.py"},
            ],
            "edges": [],
        }

        self.assertEqual(find_dependency_path(module_map, "missing", "b"), {
            "status": "missing_start", "path": [], "shortest_paths": 0,
        })
        self.assertEqual(find_dependency_path(module_map, "a", "missing"), {
            "status": "missing_end", "path": [], "shortest_paths": 0,
        })
        self.assertEqual(find_dependency_path(module_map, "a", "b"), {
            "status": "unreachable", "path": [], "shortest_paths": 0,
        })

    def test_find_dependency_path_handles_same_module_and_long_paths(self):
        self.assertEqual(find_dependency_path({
            "nodes": [{"id": "same", "path": "same.py"}],
            "edges": [{"source": "same", "target": "same", "line": 1}],
        }, "same", "same"), {
            "status": "same", "path": ["same"], "shortest_paths": 1,
        })

        module_ids = [f"module_{index:04d}" for index in range(2000)]
        module_map = {
            "nodes": [{"id": module_id, "path": f"{module_id}.py"}
                      for module_id in module_ids],
            "edges": [
                {"source": source, "target": target, "line": 1}
                for source, target in zip(module_ids, module_ids[1:])
            ],
        }

        self.assertEqual(find_dependency_path(module_map, module_ids[0], module_ids[-1]), {
            "status": "found", "path": module_ids, "shortest_paths": 1,
        })

    def test_find_dependency_cycles_lists_simple_cycles_in_stable_order(self):
        module_map = {
            "nodes": [{"id": module_id, "path": f"{module_id}.py"} for module_id in [
                "d", "c", "b", "a",
            ]],
            "edges": [
                {"source": "b", "target": "a", "line": 1},
                {"source": "c", "target": "b", "line": 1},
                {"source": "a", "target": "c", "line": 1},
                {"source": "c", "target": "a", "line": 1},
                {"source": "b", "target": "c", "line": 1},
                {"source": "a", "target": "b", "line": 1},
                {"source": "a", "target": "b", "line": 2},
                {"source": "d", "target": "d", "line": 1},
            ],
        }

        self.assertEqual(find_dependency_cycles(module_map), [
            {"modules": ["a", "b"], "path": ["a", "b", "a"]},
            {"modules": ["a", "b", "c"], "path": ["a", "b", "c", "a"]},
            {"modules": ["a", "c"], "path": ["a", "c", "a"]},
            {"modules": ["a", "c", "b"], "path": ["a", "c", "b", "a"]},
            {"modules": ["b", "c"], "path": ["b", "c", "b"]},
            {"modules": ["d"], "path": ["d", "d"]},
        ])

    def test_find_dependency_cycles_returns_empty_for_acyclic_graph(self):
        module_map = {
            "nodes": [{"id": module_id, "path": f"{module_id}.py"} for module_id in [
                "a", "b", "c",
            ]],
            "edges": [
                {"source": "a", "target": "b", "line": 1},
                {"source": "b", "target": "c", "line": 1},
            ],
        }

        self.assertEqual(find_dependency_cycles(module_map), [])

    def test_find_dependency_cycle_groups_returns_stable_component_representatives(self):
        module_map = {
            "nodes": [{"id": module_id, "path": f"{module_id}.py"} for module_id in [
                "z", "n", "m", "c", "b", "a",
            ]],
            "edges": [
                {"source": "z", "target": "z", "line": 1},
                {"source": "b", "target": "c", "line": 1},
                {"source": "m", "target": "n", "line": 1},
                {"source": "a", "target": "c", "line": 1},
                {"source": "n", "target": "m", "line": 1},
                {"source": "c", "target": "a", "line": 1},
                {"source": "a", "target": "b", "line": 1},
            ],
        }

        expected_groups = [
            {"modules": ["a", "b", "c"], "path": ["a", "b", "c", "a"]},
            {"modules": ["m", "n"], "path": ["m", "n", "m"]},
            {"modules": ["z"], "path": ["z", "z"]},
        ]
        self.assertEqual(find_dependency_cycle_groups(module_map), expected_groups)

        reversed_module_map = {
            "nodes": list(reversed(module_map["nodes"])),
            "edges": list(reversed(module_map["edges"])),
        }
        self.assertEqual(
            find_dependency_cycle_groups(reversed_module_map), expected_groups,
        )

    def test_find_dependency_cycle_groups_returns_empty_for_acyclic_graph(self):
        module_map = {
            "nodes": [{"id": module_id, "path": f"{module_id}.py"} for module_id in [
                "a", "b", "c",
            ]],
            "edges": [
                {"source": "a", "target": "b", "line": 1},
                {"source": "b", "target": "c", "line": 1},
            ],
        }

        self.assertEqual(find_dependency_cycle_groups(module_map), [])

    def test_cycle_report_preserves_simple_cycles_and_resolves_source_locations(self):
        with TemporaryDirectory() as temporary:
            project = Path(temporary)
            source = project / "src"
            source.mkdir()
            for filename, content in {
                "alpha.py": "import beta\nimport gamma\nimport beta\n",
                "beta.py": "import gamma\n",
                "gamma.py": "import alpha\n",
            }.items():
                (source / filename).write_text(content, encoding="utf-8")
            module_map = analyze_modules(project)

            self.assertEqual(find_dependency_cycles(module_map), [
                {"modules": ["alpha", "beta", "gamma"],
                 "path": ["alpha", "beta", "gamma", "alpha"]},
                {"modules": ["alpha", "gamma"], "path": ["alpha", "gamma", "alpha"]},
            ])
            report = export_dependency_cycle_markdown(module_map)
            self.assertIn("- 循环组数：1\n", report)
            self.assertIn("代表闭环路径：alpha -> beta -> gamma -> alpha\n", report)
            for source_id, target_id in [
                ("alpha", "beta"), ("beta", "gamma"), ("gamma", "alpha"),
            ]:
                relative_path = f"src/{source_id}.py"
                self.assertEqual(
                    (project / relative_path).read_text(encoding="utf-8").splitlines()[0],
                    f"import {target_id}",
                )
                self.assertIn(f"- {relative_path}:1：{source_id} -> {target_id}\n", report)
            self.assertEqual(export_dependency_cycle_markdown({
                "nodes": list(reversed(module_map["nodes"])),
                "edges": list(reversed(module_map["edges"])),
            }), report)

    def test_find_dependency_cycles_skips_dense_acyclic_regions(self):
        module_ids = [f"module_{index:04d}" for index in range(200)]
        module_map = {
            "nodes": [{"id": module_id, "path": f"{module_id}.py"}
                      for module_id in module_ids],
            "edges": [
                {"source": source, "target": target, "line": 1}
                for index, source in enumerate(module_ids)
                for target in module_ids[index + 1:]
            ],
        }

        self.assertEqual(find_dependency_cycles(module_map), [])

        module_map["nodes"].extend([
            {"id": "cycle_a", "path": "cycle_a.py"},
            {"id": "cycle_b", "path": "cycle_b.py"},
        ])
        module_map["edges"].extend([
            {"source": "cycle_a", "target": "cycle_b", "line": 1},
            {"source": "cycle_b", "target": "cycle_a", "line": 1},
            {"source": "cycle_b", "target": module_ids[0], "line": 1},
        ])

        self.assertEqual(find_dependency_cycles(module_map), [
            {"modules": ["cycle_a", "cycle_b"],
             "path": ["cycle_a", "cycle_b", "cycle_a"]},
        ])

    def test_find_dependency_cycles_handles_long_dependency_paths(self):
        module_ids = [f"module_{index:04d}" for index in range(2000)]
        module_map = {
            "nodes": [{"id": module_id, "path": f"{module_id}.py"}
                      for module_id in module_ids],
            "edges": [
                {"source": source, "target": target, "line": 1}
                for source, target in zip(module_ids, module_ids[1:])
            ],
        }

        self.assertEqual(find_dependency_cycles(module_map), [])

        module_map["edges"].append({
            "source": module_ids[-1], "target": module_ids[0], "line": 1,
        })

        self.assertEqual(find_dependency_cycles(module_map), [
            {"modules": module_ids, "path": [*module_ids, module_ids[0]]},
        ])

    def test_rank_coupling_hotspots_counts_distinct_edges_and_sorts_deterministically(self):
        module_map = {
            "nodes": [
                {"id": "pkg.alpha", "path": "src/pkg/alpha.py"},
                {"id": "pkg.beta", "path": "src/pkg/beta.py"},
                {"id": "pkg.gamma", "path": "src/pkg/gamma.py"},
                {"id": "pkg.delta", "path": "src/pkg/delta.py"},
                {"id": "pkg.eta", "path": "src/pkg/eta.py"},
                {"id": "pkg.theta", "path": "src/pkg/theta.py"},
                {"id": "pkg.omega", "path": "src/pkg/omega.py"},
            ],
            "edges": [
                {"source": "pkg.alpha", "target": "pkg.beta", "line": 1},
                {"source": "pkg.alpha", "target": "pkg.beta", "line": 4},
                {"source": "pkg.gamma", "target": "pkg.beta", "line": 1},
                {"source": "pkg.beta", "target": "pkg.alpha", "line": 1},
                {"source": "pkg.delta", "target": "pkg.alpha", "line": 1},
                {"source": "pkg.eta", "target": "pkg.omega", "line": 1},
                {"source": "pkg.theta", "target": "pkg.omega", "line": 1},
                {"source": "pkg.eta", "target": "pkg.theta", "line": 1},
                {"source": "pkg.theta", "target": "pkg.eta", "line": 1},
            ],
        }

        self.assertEqual(rank_coupling_hotspots(module_map), [
            {
                "id": "pkg.alpha",
                "path": "src/pkg/alpha.py",
                "depended_on_by": 2,
                "dependencies": 1,
                "total_associations": 3,
            },
            {
                "id": "pkg.beta",
                "path": "src/pkg/beta.py",
                "depended_on_by": 2,
                "dependencies": 1,
                "total_associations": 3,
            },
            {
                "id": "pkg.eta",
                "path": "src/pkg/eta.py",
                "depended_on_by": 1,
                "dependencies": 2,
                "total_associations": 3,
            },
            {
                "id": "pkg.theta",
                "path": "src/pkg/theta.py",
                "depended_on_by": 1,
                "dependencies": 2,
                "total_associations": 3,
            },
            {
                "id": "pkg.omega",
                "path": "src/pkg/omega.py",
                "depended_on_by": 2,
                "dependencies": 0,
                "total_associations": 2,
            },
            {
                "id": "pkg.delta",
                "path": "src/pkg/delta.py",
                "depended_on_by": 0,
                "dependencies": 1,
                "total_associations": 1,
            },
            {
                "id": "pkg.gamma",
                "path": "src/pkg/gamma.py",
                "depended_on_by": 0,
                "dependencies": 1,
                "total_associations": 1,
            },
        ])

        self.assertEqual(
            [row["id"] for row in rank_coupling_hotspots(module_map, limit=3)],
            ["pkg.alpha", "pkg.beta", "pkg.eta"],
        )

    def test_rank_coupling_hotspots_requires_positive_integer_limit(self):
        with self.assertRaises(ValueError):
            rank_coupling_hotspots({"nodes": [], "edges": []}, limit=0)
        with self.assertRaises(ValueError):
            rank_coupling_hotspots({"nodes": [], "edges": []}, limit=1.5)

    def test_src_layout_resolves_mutual_relative_imports_deterministically(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "src" / "pkg"
            package.mkdir(parents=True)
            (package / "beta.py").write_text("from .alpha import run\n", encoding="utf-8")
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "alpha.py").write_text(
                "from . import beta\nimport pkg.beta\n", encoding="utf-8"
            )

            expected = {
                "nodes": [
                    {"id": "pkg", "path": "src/pkg/__init__.py"},
                    {"id": "pkg.alpha", "path": "src/pkg/alpha.py"},
                    {"id": "pkg.beta", "path": "src/pkg/beta.py"},
                ],
                "edges": [
                    {"source": "pkg.alpha", "target": "pkg.beta", "line": 1},
                    {"source": "pkg.beta", "target": "pkg.alpha", "line": 1},
                ],
                "skipped": [],
            }

            self.assertEqual(analyze_modules(root), expected)
            self.assertEqual(analyze_modules(root), expected)

    def test_unrelated_modules_have_no_edges(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "source.py").write_text("import os\n", encoding="utf-8")
            (root / "standalone.py").write_text("value = 1\n", encoding="utf-8")

            result = analyze_modules(root)

        self.assertEqual(result["nodes"], [
            {"id": "source", "path": "source.py"},
            {"id": "standalone", "path": "standalone.py"},
        ])
        self.assertEqual(result["edges"], [])
        self.assertEqual(result["skipped"], [])

    def test_syntax_errors_are_skipped_and_vendor_directories_are_ignored(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "src" / "app"
            (package / "vendor").mkdir(parents=True)
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "main.py").write_text("value = 1\n", encoding="utf-8")
            (package / "broken.py").write_text("def unfinished(:\n", encoding="utf-8")
            (package / "vendor" / "ignored.py").write_text("value = 2\n", encoding="utf-8")

            result = analyze_modules(root)

        self.assertEqual(result["nodes"], [
            {"id": "app", "path": "src/app/__init__.py"},
            {"id": "app.main", "path": "src/app/main.py"},
        ])
        self.assertEqual(result["edges"], [])
        self.assertEqual(result["skipped"], ["src/app/broken.py"])


if __name__ == "__main__":
    unittest.main()
