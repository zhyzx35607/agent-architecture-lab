"""Exercise dependency-path analysis through the public CLI."""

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


def _run(project, command, *arguments):
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-u",
            "-m",
            CLI_MODULE,
            command,
            "--workspace",
            str(project),
            *arguments,
        ],
        cwd=ROOT,
        env=_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )


def _run_path(project, source, target):
    completed = _run(
        project,
        "path",
        "--start",
        source,
        "--end",
        target,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    return completed.stdout


def _write_project(project):
    source = project / "src"
    source.mkdir(parents=True)
    modules = {
        "direct_edge.py": "import direct_target\n",
        "direct_target.py": "DIRECT = True\n",
        "a.py": "import b\n",
        "b.py": "import c\n",
        "c.py": "import target\n",
        "target.py": "TARGET = True\n",
        "isolated.py": "ISOLATED = True\n",
        "cycle_one.py": "import cycle_two\n",
        "cycle_two.py": "import cycle_one\n",
        "fork.py": "import left\nimport right\n",
        "left.py": "import join\n",
        "right.py": "import join\n",
        "join.py": "JOIN = True\n",
    }
    for filename, content in modules.items():
        (source / filename).write_text(content, encoding="utf-8")


def verify():
    temporary_parent = Path(os.environ.get("TMPDIR") or gettempdir())
    with TemporaryDirectory(
        prefix="dependency-path-smoke-", dir=temporary_parent
    ) as temporary:
        temporary_root = Path(temporary)
        assert temporary_root.resolve().is_relative_to(temporary_parent.resolve())
        project = temporary_root / "project"
        project.mkdir()
        _write_project(project)

        direct = _run_path(project, "direct_edge", "direct_target")
        assert "direct_edge → direct_target" in direct, direct
        assert "边数：1" in direct, direct
        assert "关系：直接依赖" in direct, direct

        indirect = _run_path(project, "a", "target")
        assert "a → b → c → target" in indirect, indirect
        assert "边数：3" in indirect, indirect
        assert "关系：间接依赖" in indirect, indirect

        non_unique = _run_path(project, "fork", "join")
        assert (
            "fork → left → join" in non_unique
            or "fork → right → join" in non_unique
        ), non_unique
        assert "边数：2" in non_unique, non_unique
        assert "条等长最短路径" in non_unique, non_unique
        assert "并非唯一" in non_unique, non_unique
        assert _run_path(project, "fork", "join") == non_unique

        unreachable = _run_path(project, "target", "a")
        assert "不可达" in unreachable, unreachable
        assert "不会将反向依赖视为可达路径" in unreachable, unreachable
        assert "target" in unreachable and "a" in unreachable, unreachable

        missing_source = _run_path(project, "missing_source", "target")
        assert "起点模块不存在" in missing_source, missing_source
        assert "missing_source" in missing_source, missing_source

        missing_target = _run_path(project, "a", "missing_target")
        assert "终点模块不存在" in missing_target, missing_target
        assert "missing_target" in missing_target, missing_target

        same_module = _run_path(project, "a", "a")
        assert "起点与终点同名" in same_module, same_module
        assert "不属于直接或间接依赖" in same_module, same_module

        cycles = _run(project, "cycles")
        assert cycles.returncode == 0, cycles.stderr or cycles.stdout
        assert "- 循环组数：1" in cycles.stdout, cycles.stdout
        assert "cycle_one（src/cycle_one.py）" in cycles.stdout, cycles.stdout
        assert "cycle_two（src/cycle_two.py）" in cycles.stdout, cycles.stdout
        assert (
            "代表闭环路径：cycle_one -> cycle_two -> cycle_one" in cycles.stdout
        ), cycles.stdout
        assert "src/cycle_one.py:1：cycle_one -> cycle_two" in cycles.stdout
        assert "src/cycle_two.py:1：cycle_two -> cycle_one" in cycles.stdout

    assert not temporary_root.exists(), temporary_root


def main():
    verify()
    print(
        "依赖路径 CLI 冒烟检查通过：已验证直接与间接路径、等长最短路径、"
        "不可达与不存在端点、相同端点，以及循环组的闭环和导入位置。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
