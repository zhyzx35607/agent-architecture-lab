"""Exercise direct Mermaid dependency-map export through the public CLI."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir


ROOT = Path(__file__).resolve().parents[1]
CLI_MODULE = "agent_architecture_lab.agent_comparison"
EMPTY_GRAPH = (
    "flowchart TD\n"
    "    %% 未发现可绘制的 Python 模块依赖关系\n"
)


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


def _run_export(project, command="export-mermaid", output=None):
    arguments = [
        sys.executable,
        "-X",
        "utf8",
        "-u",
        "-m",
        CLI_MODULE,
        command,
        "--workspace",
        str(project),
    ]
    if output is not None:
        arguments.extend(("--output", str(output)))
    return subprocess.run(
        arguments,
        cwd=ROOT,
        env=_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )


def _repository_snapshot():
    snapshot = {}
    for directory, directories, filenames in os.walk(ROOT):
        directories[:] = [name for name in directories if name != ".git"]
        directory_path = Path(directory)
        for filename in filenames:
            path = directory_path / filename
            if path.is_symlink():
                continue
            stat = path.stat()
            snapshot[path.relative_to(ROOT).as_posix()] = (stat.st_size, stat.st_mtime_ns)
    return snapshot


def _assert_graph_header(graph):
    assert graph.startswith("flowchart TD\n"), graph
    assert graph.endswith("\n"), "Mermaid output should end with a newline"
    assert "\r" not in graph, "Mermaid output should use LF line endings"
    assert "```" not in graph, "Mermaid output should not have Markdown fences"


def _assert_node(graph, module_id, relative_path):
    assert f'{module_id}<br/>{relative_path}' in graph, graph


def _write_modules(project, modules):
    source = project / "src"
    source.mkdir(parents=True)
    for filename, content in modules.items():
        (source / filename).write_text(content, encoding="utf-8", newline="\n")


def verify():
    repository_snapshot = _repository_snapshot()
    temporary_parent = Path(os.environ.get("TMPDIR") or gettempdir())
    with TemporaryDirectory(prefix="dependency-mermaid-export-", dir=temporary_parent) as temporary:
        temporary_root = Path(temporary)

        empty_project = temporary_root / "empty-project"
        empty_project.mkdir()
        completed = _run_export(empty_project)
        assert completed.returncode == 0, completed.stderr or completed.stdout
        assert completed.stdout == EMPTY_GRAPH, completed.stdout
        assert completed.stderr == "", completed.stderr

        isolated_project = temporary_root / "isolated-project"
        isolated_project.mkdir()
        _write_modules(
            isolated_project,
            {
                "alpha.py": "import json\nALPHA = 1\n",
                "beta.py": "from pathlib import Path\nBETA = Path\n",
            },
        )
        isolated_output = temporary_root / "exports" / "isolated.mmd"
        completed = _run_export(isolated_project, output=isolated_output)
        assert completed.returncode == 0, completed.stderr or completed.stdout
        assert completed.stdout == "", completed.stdout
        assert completed.stderr == "", completed.stderr
        assert isolated_output.is_file(), isolated_output
        isolated_graph = isolated_output.read_text(encoding="utf-8")
        _assert_graph_header(isolated_graph)
        _assert_node(isolated_graph, "alpha", "src/alpha.py")
        _assert_node(isolated_graph, "beta", "src/beta.py")
        assert "-->" not in isolated_graph, isolated_graph

        connected_project = temporary_root / "connected-project"
        connected_project.mkdir()
        _write_modules(
            connected_project,
            {
                "alpha.py": "import beta\nimport json\n",
                "beta.py": "import gamma\n",
                "gamma.py": "VALUE = 1\n",
                "isolated.py": "ISOLATED = True\n",
            },
        )
        completed = _run_export(connected_project, command="mermaid")
        assert completed.returncode == 0, completed.stderr or completed.stdout
        assert completed.stderr == "", completed.stderr
        connected_graph = completed.stdout
        _assert_graph_header(connected_graph)
        for module_id, relative_path in (
            ("alpha", "src/alpha.py"),
            ("beta", "src/beta.py"),
            ("gamma", "src/gamma.py"),
            ("isolated", "src/isolated.py"),
        ):
            _assert_node(connected_graph, module_id, relative_path)
        assert connected_graph.count("-->") == 2, connected_graph
        assert "    module_0 --> module_1\n" in connected_graph, connected_graph
        assert "    module_1 --> module_2\n" in connected_graph, connected_graph

        missing_project = temporary_root / "missing-project"
        completed = _run_export(missing_project)
        assert completed.returncode == 2, completed.stdout + completed.stderr
        assert completed.stdout == "", completed.stdout
        assert completed.stderr.strip(), "Invalid workspace should explain the failure"
        assert str(missing_project) in completed.stderr, completed.stderr

    assert not temporary_root.exists(), temporary_root
    assert _repository_snapshot() == repository_snapshot


def main():
    verify()
    print(
        "Dependency Mermaid export CLI smoke passed: empty, isolated, and connected "
        "graphs plus invalid-workspace handling verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
