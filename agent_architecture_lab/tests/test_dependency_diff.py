import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from agent_architecture_lab.module_map import compare_dependency_architectures


ROOT = Path(__file__).resolve().parents[2]


def _write_snapshot(root, files):
    for relative_path, source in files.items():
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8", newline="\n")


def _before_snapshot():
    return {
        "src/pkg/__init__.py": "",
        "src/pkg/a.py": (
            "from .common import VALUE\n"
            "from .old import VALUE\n"
        ),
        "src/pkg/common.py": "VALUE = 1\n",
        "src/pkg/old.py": "VALUE = 2\n",
        "src/pkg/cycle_a.py": "from .cycle_b import VALUE\n",
        "src/pkg/cycle_b.py": "from .cycle_a import VALUE\n",
    }


def _after_snapshot():
    return {
        "src/pkg/__init__.py": "",
        "src/pkg/a.py": (
            "from .common import VALUE\n"
            "\n"
            "from .new import VALUE\n"
        ),
        "src/pkg/common.py": "VALUE = 1\n",
        "src/pkg/old.py": "VALUE = 2\n",
        "src/pkg/new.py": "VALUE = 3\n",
        "src/pkg/cycle_a.py": "VALUE = 1\n",
        "src/pkg/cycle_b.py": "VALUE = 2\n",
        "src/pkg/new_cycle_a.py": "from .new_cycle_b import VALUE\n",
        "src/pkg/new_cycle_b.py": "from .new_cycle_a import VALUE\n",
    }


class DependencyDiffTests(unittest.TestCase):
    def test_compare_reports_added_removed_edges_and_cycle_details(self):
        with TemporaryDirectory(prefix="dependency-diff-") as directory:
            root = Path(directory)
            before = root / "before"
            after = root / "after"
            _write_snapshot(before, _before_snapshot())
            _write_snapshot(after, _after_snapshot())

            result = compare_dependency_architectures(before, after)

        self.assertTrue(result["has_changes"])
        self.assertEqual(result["added_dependencies"], [{
            "source": "pkg.a",
            "target": "pkg.new",
            "source_path": "src/pkg/a.py",
            "target_path": "src/pkg/new.py",
            "line": 3,
        }])
        self.assertEqual(result["removed_dependencies"], [{
            "source": "pkg.a",
            "target": "pkg.old",
            "source_path": "src/pkg/a.py",
            "target_path": "src/pkg/old.py",
            "line": 2,
        }])

        self.assertEqual(result["added_cycles"], [{
            "modules": ["pkg.new_cycle_a", "pkg.new_cycle_b"],
            "path": [
                "pkg.new_cycle_a", "pkg.new_cycle_b", "pkg.new_cycle_a",
            ],
            "edges": [
                {
                    "source": "pkg.new_cycle_a",
                    "target": "pkg.new_cycle_b",
                    "path": "src/pkg/new_cycle_a.py",
                    "line": 1,
                },
                {
                    "source": "pkg.new_cycle_b",
                    "target": "pkg.new_cycle_a",
                    "path": "src/pkg/new_cycle_b.py",
                    "line": 1,
                },
            ],
        }])
        self.assertEqual(result["removed_cycles"], [{
            "modules": ["pkg.cycle_a", "pkg.cycle_b"],
            "path": ["pkg.cycle_a", "pkg.cycle_b", "pkg.cycle_a"],
            "edges": [
                {
                    "source": "pkg.cycle_a",
                    "target": "pkg.cycle_b",
                    "path": "src/pkg/cycle_a.py",
                    "line": 1,
                },
                {
                    "source": "pkg.cycle_b",
                    "target": "pkg.cycle_a",
                    "path": "src/pkg/cycle_b.py",
                    "line": 1,
                },
            ],
        }])

    def test_compare_same_directory_is_deterministically_unchanged(self):
        with TemporaryDirectory(prefix="dependency-diff-same-") as directory:
            root = Path(directory)
            _write_snapshot(root, _before_snapshot())

            first = compare_dependency_architectures(root, root)
            second = compare_dependency_architectures(root, root)

        expected = {
            "added_dependencies": [],
            "removed_dependencies": [],
            "added_cycles": [],
            "removed_cycles": [],
            "has_changes": False,
        }
        for result in (first, second):
            for key, value in expected.items():
                self.assertEqual(result[key], value)
            self.assertEqual(result, first)


class DependencyDiffCliTests(unittest.TestCase):
    def run_cli(self, *arguments):
        environment = os.environ.copy()
        environment.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
        environment["PYTHONPATH"] = os.pathsep.join(
            path for path in (str(ROOT), environment.get("PYTHONPATH", "")) if path
        )
        return subprocess.run(
            [sys.executable, "-m", "agent_architecture_lab.agent_comparison",
             "dependency-diff", *map(str, arguments)],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def test_dependency_diff_cli_emits_json_and_markdown_report(self):
        with TemporaryDirectory(prefix="dependency-diff-cli-") as directory:
            root = Path(directory)
            before = root / "before"
            after = root / "after"
            _write_snapshot(before, _before_snapshot())
            _write_snapshot(after, _after_snapshot())
            markdown = root / "reports" / "dependency-diff.md"

            completed = self.run_cli(
                "--before", before,
                "--after", after,
                "--markdown-output", markdown,
            )
            markdown_text = markdown.read_text(encoding="utf-8")

        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual("", completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertTrue(payload["has_changes"])
        self.assertEqual(payload["added_dependencies"][0]["source"], "pkg.a")
        self.assertEqual(payload["removed_dependencies"][0]["target"], "pkg.old")
        self.assertIn("新增依赖", markdown_text)
        self.assertIn("pkg.a", markdown_text)
        self.assertNotIn("\r", markdown_text)

    def test_dependency_diff_alias_and_same_directory_report_no_changes(self):
        with TemporaryDirectory(prefix="dependency-diff-cli-same-") as directory:
            root = Path(directory)
            _write_snapshot(root, _before_snapshot())
            environment = os.environ.copy()
            environment.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
            environment["PYTHONPATH"] = os.pathsep.join(
                path for path in (str(ROOT), environment.get("PYTHONPATH", "")) if path
            )
            completed = subprocess.run(
                [sys.executable, "-m", "agent_architecture_lab.agent_comparison",
                 "compare-dependencies", "--before", str(root), "--after", str(root)],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )

        self.assertEqual(0, completed.returncode, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertFalse(payload["has_changes"])
        self.assertIn("没有架构变化", completed.stdout)

    def test_dependency_diff_cli_rejects_missing_directory(self):
        with TemporaryDirectory(prefix="dependency-diff-cli-invalid-") as directory:
            root = Path(directory)
            valid = root / "valid"
            valid.mkdir()
            completed = self.run_cli("--before", root / "missing", "--after", valid)

        self.assertEqual(2, completed.returncode)
        self.assertEqual("", completed.stdout)
        self.assertIn("依赖差异分析失败", completed.stderr)


if __name__ == "__main__":
    unittest.main()
