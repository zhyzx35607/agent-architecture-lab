"""Exercise architecture dependency-diff analysis through the public CLI."""

import os
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir


ROOT = Path(__file__).resolve().parents[1]
CLI_MODULE = "agent_architecture_lab.agent_comparison"


def _environment():
    return dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(
            part for part in (str(ROOT), os.environ.get("PYTHONPATH", "")) if part
        ),
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        PYTHONDONTWRITEBYTECODE="1",
    )


def _run_cli(before, after, markdown_path=None, command="dependency-diff"):
    command_line = [
        sys.executable,
        "-X",
        "utf8",
        "-u",
        "-m",
        CLI_MODULE,
        command,
        "--before",
        str(before),
        "--after",
        str(after),
    ]
    if markdown_path is not None:
        command_line.extend(("--markdown-output", str(markdown_path)))
    return subprocess.run(
        command_line,
        cwd=ROOT,
        env=_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )


def _write_project(project, sources):
    source = project / "src"
    source.mkdir(parents=True, exist_ok=True)
    for filename, content in sources.items():
        path = source / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _project_snapshot(project):
    return {
        path.relative_to(project).as_posix(): path.read_bytes()
        for path in sorted(project.rglob("*"))
        if path.is_file()
    }


def _normalise_arrows(output):
    return output.replace("→", "->")


def _assert_dependency(output, source, target):
    normalised = _normalise_arrows(output)
    assert f"{source} -> {target}" in normalised, output


def _assert_cycle(output, *modules):
    cycle = " -> ".join((*modules, modules[0]))
    assert cycle in _normalise_arrows(output), output


def _before_sources():
    return {
        "alpha.py": "import beta\nimport shared\n",
        "beta.py": "import shared\n",
        "shared.py": "VALUE = 1\n",
        "stable.py": "import shared\n",
        "unchanged.py": "VALUE = 'unchanged'\n",
        "cycle_left.py": "import cycle_right\n",
        "cycle_right.py": "import cycle_left\n",
    }


def _after_sources():
    return {
        "alpha.py": "import beta\nimport shared\nimport added\n",
        "beta.py": "VALUE = 2\n",
        "shared.py": "VALUE = 1\n",
        "stable.py": "import shared\n",
        "unchanged.py": "VALUE = 'unchanged'\n",
        "added.py": "VALUE = 3\n",
        "cycle_left.py": "VALUE = 'cycle removed'\n",
        "cycle_right.py": "import cycle_left\n",
        "new_cycle_left.py": "import new_cycle_right\n",
        "new_cycle_right.py": "import new_cycle_left\n",
    }


def verify():
    temporary_parent = Path(os.environ.get("TMPDIR") or gettempdir())
    with TemporaryDirectory(
        prefix="architecture-dependency-diff-smoke-", dir=temporary_parent
    ) as temporary:
        temporary_root = Path(temporary)
        assert temporary_root.resolve().is_relative_to(temporary_parent.resolve())
        before = temporary_root / "before"
        after = temporary_root / "after"
        before.mkdir()
        after.mkdir()
        _write_project(before, _before_sources())
        _write_project(after, _after_sources())

        before_snapshot = _project_snapshot(before)
        after_snapshot = _project_snapshot(after)
        markdown_path = temporary_root / "dependency-diff.md"
        completed = _run_cli(before, after, markdown_path)
        assert completed.returncode == 0, completed.stderr or completed.stdout
        assert completed.stderr == "", completed.stderr
        payload = json.loads(completed.stdout)
        assert payload["has_changes"] is True, payload
        assert payload["added_dependencies"] == [{
            "source": "alpha",
            "target": "added",
            "source_path": "src/alpha.py",
            "target_path": "src/added.py",
            "line": 3,
        }], payload
        assert payload["removed_dependencies"] == [{
            "source": "beta",
            "target": "shared",
            "source_path": "src/beta.py",
            "target_path": "src/shared.py",
            "line": 1,
        }], payload
        added_cycles = {
            tuple(cycle["path"]) for cycle in payload["added_cycles"]
        }
        removed_cycles = {
            tuple(cycle["path"]) for cycle in payload["removed_cycles"]
        }
        assert added_cycles == {
            ("new_cycle_left", "new_cycle_right", "new_cycle_left")
        }, payload
        assert removed_cycles == {
            ("cycle_left", "cycle_right", "cycle_left")
        }, payload
        assert markdown_path.is_file(), markdown_path
        markdown = markdown_path.read_text(encoding="utf-8")
        assert markdown.strip(), markdown_path
        assert "# 架构依赖变更报告" in markdown, markdown
        assert "新增依赖" in markdown and "移除依赖" in markdown, markdown
        assert "新增循环依赖" in markdown, markdown
        assert "已消除循环依赖" in markdown, markdown
        assert "alpha" in markdown and "added" in markdown, markdown
        assert "beta" in markdown and "shared" in markdown, markdown
        assert "new_cycle_left" in markdown and "new_cycle_right" in markdown, markdown
        assert _project_snapshot(before) == before_snapshot
        assert _project_snapshot(after) == after_snapshot

        completed = _run_cli(before, before, command="compare-dependencies")
        assert completed.returncode == 0, completed.stderr or completed.stdout
        assert completed.stderr == "", completed.stderr
        no_change_payload = json.loads(completed.stdout)
        assert no_change_payload["has_changes"] is False, no_change_payload
        assert (
            "没有架构变化" in completed.stdout
            or "无架构变化" in completed.stdout
            or "无变化" in completed.stdout
        ), completed.stdout
        assert _project_snapshot(before) == before_snapshot

    assert not temporary_root.exists(), temporary_root


def main():
    verify()
    print(
        "Architecture dependency-diff CLI smoke passed: dependency and cycle changes, "
        "no-change handling, Markdown export, and input immutability verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
