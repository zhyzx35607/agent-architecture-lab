"""Exercise the public coupling-hotspots CLI against a temporary Python project."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_ROWS = [
    (1, "src/app/main.py", 1, 2, 3),
    (2, "src/core/store.py", 2, 0, 2),
    (3, "src/core/api.py", 1, 1, 2),
    (4, "src/plugin/entry.py", 0, 1, 1),
    (5, "src/a_idle.py", 0, 0, 0),
    (6, "src/z_idle.py", 0, 0, 0),
]
EXPECTED_HEADER = ["排名", "模块路径", "被依赖模块数", "依赖模块数", "总关联数"]


def _run_cli(project, limit, markdown_path=None):
    command = [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "agent_architecture_lab.agent_comparison",
        "hotspots",
        "--workspace",
        str(project),
        "--limit",
        str(limit),
    ]
    if markdown_path:
        command.extend(("--markdown-output", str(markdown_path)))
    environment = dict(
        os.environ,
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )


def _table_rows(output):
    lines = [line for line in output.splitlines() if line.startswith("|")]
    assert len(lines) >= 2, output
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    assert header == EXPECTED_HEADER, header
    rows = []
    for line in lines[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        rows.append((int(cells[0]), cells[1], int(cells[2]), int(cells[3]), int(cells[4])))
    return lines, rows


def _write_fixture(project):
    app = project / "src" / "app"
    core = project / "src" / "core"
    plugin = project / "src" / "plugin"
    for package in (app, core, plugin):
        package.mkdir(parents=True, exist_ok=True)
    (app / "main.py").write_text(
        "import core.store\nimport core.api\n", encoding="utf-8"
    )
    (core / "api.py").write_text("import core.store\n", encoding="utf-8")
    (core / "store.py").write_text("STORE = True\n", encoding="utf-8")
    (plugin / "entry.py").write_text("import app.main\n", encoding="utf-8")
    (project / "src" / "a_idle.py").write_text("VALUE = 1\n", encoding="utf-8")
    (project / "src" / "z_idle.py").write_text("VALUE = 2\n", encoding="utf-8")


def verify():
    temporary_parent = os.environ.get("TMPDIR") or None
    with TemporaryDirectory(prefix="coupling-hotspots-smoke-", dir=temporary_parent) as temporary:
        temporary_root = Path(temporary)
        if temporary_parent:
            assert temporary_root.resolve().is_relative_to(Path(temporary_parent).resolve())
        project = temporary_root / "project"
        project.mkdir()
        _write_fixture(project)

        markdown_path = temporary_root / "hotspots.md"
        completed = _run_cli(project, 10, markdown_path)
        assert completed.returncode == 0, completed.stderr or completed.stdout
        table_lines, rows = _table_rows(completed.stdout)
        assert rows == EXPECTED_ROWS, rows
        assert markdown_path.is_file(), markdown_path
        expected_markdown = "# 模块耦合热点\n\n" + "\n".join(table_lines) + "\n"
        assert markdown_path.read_text(encoding="utf-8") == expected_markdown

        limited_markdown = temporary_root / "limited-hotspots.md"
        limited = _run_cli(project, 2, limited_markdown)
        assert limited.returncode == 0, limited.stderr or limited.stdout
        limited_lines, limited_rows = _table_rows(limited.stdout)
        assert limited_rows == EXPECTED_ROWS[:2], limited_rows
        assert limited_markdown.read_text(encoding="utf-8") == (
            "# 模块耦合热点\n\n" + "\n".join(limited_lines) + "\n"
        )

    assert not temporary_root.exists(), temporary_root


def main():
    verify()
    print(
        "Coupling-hotspots CLI smoke passed: fan-in, dependencies, total, stable ordering, "
        "limit handling, and Markdown export verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
