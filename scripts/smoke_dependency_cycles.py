"""Exercise dependency-cycle analysis through the public CLI."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_CYCLE_MARKDOWN = (
    "# 模块循环依赖报告\n\n"
    "- 循环组数：1\n\n"
    "## 循环组 1\n\n"
    "成员模块：\n"
    "- alpha（src/alpha.py）\n"
    "- beta（src/beta.py）\n"
    "- gamma（src/gamma.py）\n\n"
    "代表闭环路径：alpha -> beta -> gamma -> alpha\n\n"
    "闭环导入位置：\n"
    "- src/alpha.py:1：alpha -> beta\n"
    "- src/beta.py:1：beta -> gamma\n"
    "- src/gamma.py:1：gamma -> alpha\n"
)
EXPECTED_EMPTY_MARKDOWN = (
    "# 模块循环依赖报告\n\n"
    "- 循环组数：0\n\n"
    "未发现循环依赖。\n"
)


def _run_cli(project, markdown_path):
    environment = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(
            part for part in (str(ROOT), os.environ.get("PYTHONPATH", "")) if part
        ),
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_architecture_lab.agent_comparison",
            "cycles",
            "--workspace",
            str(project),
            "--markdown-output",
            str(markdown_path),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )


def _write_project(project, sources):
    source = project / "src"
    source.mkdir(parents=True)
    for filename, content in sources.items():
        (source / filename).write_text(content, encoding="utf-8")


def _project_snapshot(project):
    return {
        path.relative_to(project).as_posix(): path.read_bytes()
        for path in sorted(project.rglob("*"))
        if path.is_file()
    }


def verify():
    with TemporaryDirectory(prefix="dependency-cycles-smoke-") as temporary:
        temporary_root = Path(temporary)

        cyclic_project = temporary_root / "cyclic-project"
        cyclic_project.mkdir()
        _write_project(
            cyclic_project,
            {
                "alpha.py": "import beta\nimport gamma\n",
                "beta.py": "import gamma\n",
                "gamma.py": "import alpha\n",
            },
        )
        cyclic_project_snapshot = _project_snapshot(cyclic_project)
        cycle_markdown = temporary_root / "cycles.md"
        completed = _run_cli(cyclic_project, cycle_markdown)
        assert completed.returncode == 0, completed.stderr or completed.stdout
        assert completed.stderr == "", completed.stderr
        assert completed.stdout == EXPECTED_CYCLE_MARKDOWN + (
            f"Markdown 报告：{cycle_markdown}\n"
        ), completed.stdout
        assert f"Markdown 报告：{cycle_markdown}" in completed.stdout, completed.stdout
        assert "- 循环组数：1" in completed.stdout, completed.stdout
        assert "alpha（src/alpha.py）" in completed.stdout, completed.stdout
        assert "beta（src/beta.py）" in completed.stdout, completed.stdout
        assert "gamma（src/gamma.py）" in completed.stdout, completed.stdout
        assert "alpha -> beta -> gamma -> alpha" in completed.stdout, completed.stdout
        assert "src/alpha.py:1：alpha -> beta" in completed.stdout, completed.stdout
        assert "src/beta.py:1：beta -> gamma" in completed.stdout, completed.stdout
        assert "src/gamma.py:1：gamma -> alpha" in completed.stdout, completed.stdout
        assert cycle_markdown.is_file(), cycle_markdown
        assert cycle_markdown.read_text(encoding="utf-8") == EXPECTED_CYCLE_MARKDOWN
        assert _project_snapshot(cyclic_project) == cyclic_project_snapshot

        dag_project = temporary_root / "dag-project"
        dag_project.mkdir()
        _write_project(
            dag_project,
            {
                "alpha.py": "import beta\nimport gamma\n",
                "beta.py": "import gamma\n",
                "gamma.py": "VALUE = 1\n",
            },
        )
        dag_project_snapshot = _project_snapshot(dag_project)
        empty_markdown = temporary_root / "empty-cycles.md"
        completed = _run_cli(dag_project, empty_markdown)
        assert completed.returncode == 0, completed.stderr or completed.stdout
        assert completed.stderr == "", completed.stderr
        assert completed.stdout == EXPECTED_EMPTY_MARKDOWN + (
            f"Markdown 报告：{empty_markdown}\n"
        ), completed.stdout
        assert f"Markdown 报告：{empty_markdown}" in completed.stdout, completed.stdout
        assert "未发现循环依赖。" in completed.stdout, completed.stdout
        assert "代表闭环路径：" not in completed.stdout
        assert empty_markdown.is_file(), empty_markdown
        assert empty_markdown.read_text(encoding="utf-8") == EXPECTED_EMPTY_MARKDOWN
        assert _project_snapshot(dag_project) == dag_project_snapshot

        missing_project = temporary_root / "missing-project"
        invalid_markdown = temporary_root / "invalid-cycles.md"
        completed = _run_cli(missing_project, invalid_markdown)
        assert completed.returncode == 2, completed.stderr or completed.stdout
        assert "工作区必须是存在的普通目录" in completed.stderr, completed.stderr
        assert "未发现循环依赖。" not in completed.stdout, completed.stdout
        assert not invalid_markdown.exists(), invalid_markdown

    assert not temporary_root.exists(), temporary_root


def main():
    verify()
    print("循环依赖 CLI 冒烟检查通过：闭环、无环和 Markdown 报告均已验证。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
