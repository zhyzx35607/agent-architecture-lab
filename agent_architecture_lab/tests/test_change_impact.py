import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_architecture_lab.module_map import analyze_change_impact


class ChangeImpactTests(unittest.TestCase):
    def _git(self, root, *arguments):
        result = subprocess.run(
            ["git", *arguments],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def _commit_baseline(self, root):
        self._git(root, "init", "-q")
        self._git(root, "config", "user.name", "Architecture Tests")
        self._git(root, "config", "user.email", "architecture-tests@example.invalid")
        self._git(root, "add", ".")
        self._git(root, "commit", "-qm", "建立测试基线")
        return self._git(root, "rev-parse", "HEAD")

    def test_reports_changed_modules_and_reverse_dependency_paths_stably(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "src" / "shop"
            package.mkdir(parents=True)
            (package / "z_client.py").write_text(
                "from shop.core import validate\n", encoding="utf-8"
            )
            (package / "service.py").write_text(
                "from shop.core import validate\n", encoding="utf-8"
            )
            (package / "core.py").write_text(
                "def validate():\n    return True\n", encoding="utf-8"
            )
            (package / "a_client.py").write_text(
                "from shop.service import validate\n", encoding="utf-8"
            )
            base = self._commit_baseline(root)

            (package / "core.py").write_text(
                "def validate():\n    return False\n", encoding="utf-8"
            )
            (package / "new_feature.py").write_text(
                "def run():\n    return True\n", encoding="utf-8"
            )
            self._git(root, "add", "src/shop/new_feature.py")

            expected = {
                "changed_modules": [
                    {"id": "shop.core", "path": "src/shop/core.py"},
                    {"id": "shop.new_feature", "path": "src/shop/new_feature.py"},
                ],
                "affected_modules": [
                    {
                        "id": "shop.a_client",
                        "path": "src/shop/a_client.py",
                        "dependency_path": [
                            "shop.a_client", "shop.service", "shop.core",
                        ],
                    },
                    {
                        "id": "shop.service",
                        "path": "src/shop/service.py",
                        "dependency_path": ["shop.service", "shop.core"],
                    },
                    {
                        "id": "shop.z_client",
                        "path": "src/shop/z_client.py",
                        "dependency_path": ["shop.z_client", "shop.core"],
                    },
                ],
            }

            self.assertEqual(analyze_change_impact(root, base=base), expected)
            self.assertEqual(analyze_change_impact(root, base=base), expected)

    def test_returns_empty_changes_for_clean_workspace_using_default_base(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            module = root / "src" / "shop" / "core.py"
            module.parent.mkdir(parents=True)
            module.write_text("def validate():\n    return True\n", encoding="utf-8")
            self._commit_baseline(root)

            self.assertEqual(analyze_change_impact(root), {
                "changed_modules": [],
                "affected_modules": [],
            })

    def test_default_base_includes_staged_unstaged_and_untracked_python_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "src" / "shop"
            package.mkdir(parents=True)
            (package / "core.py").write_text(
                "VALUE = 1\n", encoding="utf-8"
            )
            (package / "consumer.py").write_text(
                "from shop import core\n", encoding="utf-8"
            )
            (package / "staged.py").write_text(
                "from shop import core\n", encoding="utf-8"
            )
            self._commit_baseline(root)

            (package / "core.py").write_text(
                "VALUE = 2\n", encoding="utf-8"
            )
            (package / "staged.py").write_text(
                "from shop import core\n\nENABLED = True\n", encoding="utf-8"
            )
            self._git(root, "add", "src/shop/staged.py")
            (package / "new_feature.py").write_text(
                "from shop import core\n", encoding="utf-8"
            )

            self.assertEqual(analyze_change_impact(root), {
                "changed_modules": [
                    {"id": "shop.core", "path": "src/shop/core.py"},
                    {
                        "id": "shop.new_feature",
                        "path": "src/shop/new_feature.py",
                    },
                    {"id": "shop.staged", "path": "src/shop/staged.py"},
                ],
                "affected_modules": [
                    {
                        "id": "shop.consumer",
                        "path": "src/shop/consumer.py",
                        "dependency_path": ["shop.consumer", "shop.core"],
                    },
                ],
            })

    def test_excludes_ignored_directories_and_shadowed_module_paths(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "core.py").write_text("VALUE = 1\n", encoding="utf-8")
            (root / "consumer.py").write_text("import core\n", encoding="utf-8")
            excluded = ["src/core.py", "vendor/module.py", ".hidden/module.py"]
            for relative_path in excluded:
                module = root / relative_path
                module.parent.mkdir(parents=True, exist_ok=True)
                module.write_text("VALUE = 1\n", encoding="utf-8")
            self._commit_baseline(root)

            for relative_path in excluded:
                (root / relative_path).write_text("VALUE = 2\n", encoding="utf-8")

            self.assertEqual(analyze_change_impact(root), {
                "changed_modules": [],
                "affected_modules": [],
            })

    def test_syntax_error_in_changed_module_keeps_baseline_dependents(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "core.py").write_text("VALUE = 1\n", encoding="utf-8")
            (root / "consumer.py").write_text("import core\n", encoding="utf-8")
            self._commit_baseline(root)

            (root / "core.py").write_text("def broken(:\n", encoding="utf-8")

            self.assertEqual(analyze_change_impact(root), {
                "changed_modules": [{"id": "core", "path": "core.py"}],
                "affected_modules": [{
                    "id": "consumer",
                    "path": "consumer.py",
                    "dependency_path": ["consumer", "core"],
                }],
            })

    def test_deleted_and_renamed_modules_use_baseline_dependency_edges(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "src" / "shop"
            package.mkdir(parents=True)
            (package / "core.py").write_text("VALUE = 1\n", encoding="utf-8")
            (package / "consumer.py").write_text(
                "from shop.core import VALUE\n", encoding="utf-8"
            )
            base = self._commit_baseline(root)

            (package / "core.py").unlink()
            deleted_result = analyze_change_impact(root, base=base)
            self.assertEqual(deleted_result["changed_modules"], [
                {"id": "shop.core", "path": "src/shop/core.py"},
            ])
            self.assertEqual(deleted_result["affected_modules"], [
                {
                    "id": "shop.consumer",
                    "path": "src/shop/consumer.py",
                    "dependency_path": ["shop.consumer", "shop.core"],
                },
            ])

            self._git(root, "mv", "src/shop/consumer.py", "src/shop/client.py")
            renamed_result = analyze_change_impact(root, base=base)
            self.assertEqual(renamed_result["changed_modules"], [
                {"id": "shop.client", "path": "src/shop/client.py"},
                {"id": "shop.consumer", "path": "src/shop/consumer.py"},
                {"id": "shop.core", "path": "src/shop/core.py"},
            ])
            self.assertEqual(renamed_result["affected_modules"], [])

    def test_subdirectory_workspace_only_reports_its_git_paths(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "packages" / "shop"
            package = workspace / "src" / "shop"
            package.mkdir(parents=True)
            (package / "core.py").write_text("VALUE = 1\n", encoding="utf-8")
            (package / "consumer.py").write_text(
                "from shop.core import VALUE\n", encoding="utf-8"
            )
            outside = root / "packages" / "other" / "module.py"
            outside.parent.mkdir(parents=True)
            outside.write_text("VALUE = 1\n", encoding="utf-8")
            base = self._commit_baseline(root)

            (package / "core.py").write_text("VALUE = 2\n", encoding="utf-8")
            outside.write_text("VALUE = 2\n", encoding="utf-8")

            self.assertEqual(analyze_change_impact(workspace, base=base), {
                "changed_modules": [
                    {"id": "shop.core", "path": "src/shop/core.py"},
                ],
                "affected_modules": [
                    {
                        "id": "shop.consumer",
                        "path": "src/shop/consumer.py",
                        "dependency_path": ["shop.consumer", "shop.core"],
                    },
                ],
            })


if __name__ == "__main__":
    unittest.main()
