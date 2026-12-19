"""Exercise dependency-cycle analysis through the public CLI."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_CYCLE_MARKDOWN = (
    "# 模块依赖环分析\n\n"
    "- 环数：2\n\n"
    "## 依赖环 1\n\n"
    "模块：\n"
    "- 模块 ID：alpha；源相对路径：src/alpha.py\n"
    "- 模块 ID：beta；源相对路径：src/beta.py\n"
    "- 模块 ID：gamma；源相对路径：src/gamma.py\n\n"
    "闭环路径：alpha -> beta -> gamma -> alpha\n\n"
    "## 依赖环 2\n\n"
    "模块：\n"
    "- 模块 ID：alpha；源相对路径：src/alpha.py\n"
    "- 模块 ID：gamma；源相对路径：src/gamma.py\n\n"
    "闭环路径：alpha -> gamma -> alpha\n"
)
EXPECTED_EMPTY_MARKDOWN = (
    "# 模块依赖环分析\n\n"
    "- 环数：0\n\n"
    "未发现模块依赖环。\n"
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
        cycle_markdown = temporary_root / "cycles.md"
        completed = _run_cli(cyclic_project, cycle_markdown)
        assert completed.returncode == 0, completed.stderr or completed.stdout
        assert "发现 2 个模块依赖环：" in completed.stdout, completed.stdout
        assert "模块 ID：alpha；源相对路径：src/alpha.py" in completed.stdout
        assert "模块 ID：beta；源相对路径：src/beta.py" in completed.stdout
        assert "模块 ID：gamma；源相对路径：src/gamma.py" in completed.stdout
        assert "闭环路径：alpha -> beta -> gamma -> alpha" in completed.stdout
        assert "闭环路径：alpha -> gamma -> alpha" in completed.stdout
        assert cycle_markdown.is_file(), cycle_markdown
        assert cycle_markdown.read_text(encoding="utf-8") == EXPECTED_CYCLE_MARKDOWN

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
        empty_markdown = temporary_root / "empty-cycles.md"
        completed = _run_cli(dag_project, empty_markdown)
        assert completed.returncode == 0, completed.stderr or completed.stdout
        assert "未发现模块依赖环。" in completed.stdout, completed.stdout
        assert "闭环路径：" not in completed.stdout
        assert empty_markdown.is_file(), empty_markdown
        assert empty_markdown.read_text(encoding="utf-8") == EXPECTED_EMPTY_MARKDOWN

        missing_project = temporary_root / "missing-project"
        invalid_markdown = temporary_root / "invalid-cycles.md"
        completed = _run_cli(missing_project, invalid_markdown)
        assert completed.returncode == 2, completed.stdout
        assert "工作区必须是存在的普通目录" in completed.stderr, completed.stderr
        assert "未发现模块依赖环。" not in completed.stdout, completed.stdout
        assert not invalid_markdown.exists(), invalid_markdown

    assert not temporary_root.exists(), temporary_root


def main():
    verify()
    print("Dependency-cycles CLI smoke passed: cycle paths and empty DAG report verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
