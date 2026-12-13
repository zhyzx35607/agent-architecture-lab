import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_architecture_lab.module_map import analyze_modules


class ModuleMapTests(unittest.TestCase):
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
