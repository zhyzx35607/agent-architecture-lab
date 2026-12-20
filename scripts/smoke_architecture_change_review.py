"""Exercise architecture dependency-diff analysis through the public CLI."""

import argparse
import json
import os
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


def _prepare_output_dir(requested_path):
    if requested_path is None:
        return None
    output_dir = Path(requested_path).expanduser().resolve()
    if output_dir.exists():
        if not output_dir.is_dir() or any(output_dir.iterdir()):
            raise ValueError(f"output directory must be empty: {output_dir}")
    else:
        output_dir.mkdir(parents=True)
    return output_dir


def _write_evidence(output_dir, runs, before, after, before_unchanged, after_unchanged):
    if output_dir is None:
        return
    dependency_run, no_change_run = runs
    (output_dir / "dependency-diff.json").write_text(
        dependency_run.stdout, encoding="utf-8", newline="\n"
    )
    (output_dir / "dependency-diff.md").write_text(
        dependency_run.markdown, encoding="utf-8", newline="\n"
    )
    (output_dir / "same-project.json").write_text(
        no_change_run.stdout, encoding="utf-8", newline="\n"
    )
    smoke_command = [sys.executable, *sys.argv]
    evidence = {
        "smoke_command": smoke_command,
        "smoke_exit_code": 0,
        "cli_runs": [
            {
                "command": dependency_run.args,
                "exit_code": dependency_run.returncode,
                "report": "dependency-diff.json",
                "markdown_report": "dependency-diff.md",
            },
            {
                "command": no_change_run.args,
                "exit_code": no_change_run.returncode,
                "report": "same-project.json",
            },
        ],
        "checks": {
            "added_and_removed_dependency_locations": True,
            "added_and_removed_cycles": True,
            "cycle_edge_locations": True,
            "cycle_edges_not_double_counted": True,
            "same_project_has_no_changes": True,
            "before_project_unchanged": before_unchanged,
            "after_project_unchanged": after_unchanged,
        },
        "implementation_notes": [
            "Analyze both directories independently and compare dependency edges by source and target module.",
            "Report each changed dependency with source path, target path, and import line.",
            "Report added and removed cycles as closed paths with a source path and line for every edge.",
            "Exclude edges already represented by added or removed cycles from ordinary dependency deltas.",
        ],
        "temporary_projects": {"before": str(before), "after": str(after)},
    }
    (output_dir / "smoke-evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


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


def verify(output_dir=None):
    temporary_parent = Path(os.environ.get("TMPDIR") or gettempdir())
    runs = []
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
        completed.markdown = markdown_path.read_text(encoding="utf-8")
        runs.append(completed)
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
        expected_cycle_edges = {
            ("new_cycle_left", "new_cycle_right", "src/new_cycle_left.py", 1),
            ("new_cycle_right", "new_cycle_left", "src/new_cycle_right.py", 1),
            ("cycle_left", "cycle_right", "src/cycle_left.py", 1),
            ("cycle_right", "cycle_left", "src/cycle_right.py", 1),
        }
        actual_cycle_edges = {
            (edge["source"], edge["target"], edge["path"], edge["line"])
            for cycle in (*payload["added_cycles"], *payload["removed_cycles"])
            for edge in cycle["edges"]
        }
        assert actual_cycle_edges == expected_cycle_edges, payload
        ordinary_edges = {
            (edge["source"], edge["target"])
            for edge in (*payload["added_dependencies"], *payload["removed_dependencies"])
        }
        assert not ordinary_edges.intersection({
            (source, target) for source, target, _, _ in expected_cycle_edges
        }), payload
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
        assert "src/new_cycle_left.py:1" in markdown, markdown
        assert "src/new_cycle_right.py:1" in markdown, markdown
        assert "src/cycle_left.py:1" in markdown, markdown
        assert "src/cycle_right.py:1" in markdown, markdown
        assert _project_snapshot(before) == before_snapshot
        assert _project_snapshot(after) == after_snapshot

        completed = _run_cli(before, before, command="compare-dependencies")
        runs.append(completed)
        assert completed.returncode == 0, completed.stderr or completed.stdout
        assert completed.stderr == "", completed.stderr
        no_change_payload = json.loads(completed.stdout)
        assert no_change_payload["has_changes"] is False, no_change_payload
        assert (
            "没有架构变化" in completed.stdout
            or "无架构变化" in completed.stdout
            or "无变化" in completed.stdout
        ), completed.stdout
        before_unchanged = _project_snapshot(before) == before_snapshot
        after_unchanged = _project_snapshot(after) == after_snapshot
        assert before_unchanged
        assert after_unchanged

        _write_evidence(
            output_dir,
            runs,
            before,
            after,
            before_unchanged,
            after_unchanged,
        )

    assert not temporary_root.exists(), temporary_root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        help="保留 JSON、Markdown、命令和退出码证据的空目录",
    )
    arguments = parser.parse_args()
    output_dir = _prepare_output_dir(arguments.output_dir)
    verify(output_dir)
    print(
        "Architecture dependency-diff CLI smoke passed: dependency and cycle changes, "
        "no-change handling, Markdown export, and input immutability verified."
    )
    if output_dir is not None:
        print(f"Smoke evidence: {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
