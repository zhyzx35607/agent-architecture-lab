"""Exercise change-impact analysis through the public CLI and Git history."""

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


def _git(project, *arguments):
    completed = subprocess.run(
        ["git", "-C", str(project), *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    return completed.stdout.strip()


def _run_cli(project, *arguments):
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-u",
            "-m",
            CLI_MODULE,
            "change-impact",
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


def _write_project(project):
    source = project / "src"
    source.mkdir(parents=True)
    modules = {
        "pricing.py": "PRICE = 1\n",
        "checkout.py": "import pricing\n\nTOTAL = pricing.PRICE\n",
        "api.py": "import checkout\n\nRESPONSE = checkout.TOTAL\n",
        "unrelated.py": "UNRELATED = True\n",
    }
    for filename, content in modules.items():
        (source / filename).write_text(content, encoding="utf-8")


def _initialize_repository(project):
    _git(project, "init", "-q")
    _git(project, "config", "user.name", "Smoke Test")
    _git(project, "config", "user.email", "smoke@example.invalid")
    _git(project, "add", "src")
    _git(project, "commit", "-m", "建立基线")
    return _git(project, "rev-parse", "HEAD")


def verify():
    temporary_parent = Path(os.environ.get("TMPDIR") or gettempdir())
    with TemporaryDirectory(
        prefix="change-impact-smoke-", dir=temporary_parent
    ) as temporary:
        temporary_root = Path(temporary)
        assert temporary_root.resolve().is_relative_to(temporary_parent.resolve())
        project = temporary_root / "project"
        project.mkdir()
        _write_project(project)
        baseline = _initialize_repository(project)

        pricing = project / "src" / "pricing.py"
        pricing.write_text("PRICE = 2\n", encoding="utf-8")
        pricing_only = _run_cli(project, "--base", baseline)
        assert pricing_only.returncode == 0, pricing_only.stderr or pricing_only.stdout
        assert "直接变更模块（1）：" in pricing_only.stdout, pricing_only.stdout
        assert "下游受影响模块（2）：" in pricing_only.stdout, pricing_only.stdout
        assert "checkout → pricing" in pricing_only.stdout, pricing_only.stdout
        assert "api → checkout → pricing" in pricing_only.stdout, pricing_only.stdout
        assert "影响类型：直接影响" in pricing_only.stdout, pricing_only.stdout
        assert "影响类型：间接影响" in pricing_only.stdout, pricing_only.stdout
        assert "unrelated" not in pricing_only.stdout, pricing_only.stdout

        checkout = project / "src" / "checkout.py"
        checkout.write_text(
            "import pricing\n\nTOTAL = pricing.PRICE\n\nCHECKOUT = True\n",
            encoding="utf-8",
        )
        _git(project, "add", "src/checkout.py")
        (project / "src" / "coupons.py").write_text(
            "import pricing\n\nCOUPON_ENABLED = True\n", encoding="utf-8"
        )

        changed = _run_cli(project)
        assert changed.returncode == 0, changed.stderr or changed.stdout
        assert "直接变更模块（3）：" in changed.stdout, changed.stdout
        assert "下游受影响模块（1）：" in changed.stdout, changed.stdout
        direct = changed.stdout.split("直接变更模块（3）：", 1)[1].split(
            "下游受影响模块（1）：", 1
        )[0]
        downstream = changed.stdout.split("下游受影响模块（1）：", 1)[1]
        assert "pricing" in direct, changed.stdout
        assert "checkout" in direct, changed.stdout
        assert "coupons" in direct, changed.stdout
        assert "api" in downstream, changed.stdout
        assert "依赖路径：api → checkout" in downstream, changed.stdout
        assert "unrelated" not in changed.stdout, changed.stdout

        _git(project, "add", "src")
        _git(project, "commit", "-m", "提交工作区变更")
        unchanged = _run_cli(project)
        assert unchanged.returncode == 0, unchanged.stderr or unchanged.stdout
        assert len(unchanged.stdout.splitlines()) <= 8, unchanged.stdout
        assert "无变化" in unchanged.stdout, unchanged.stdout
        assert "unrelated" not in unchanged.stdout, unchanged.stdout
        assert "pricing" not in unchanged.stdout, unchanged.stdout

        historical = _run_cli(project, "--base", baseline)
        assert historical.returncode == 0, historical.stderr or historical.stdout
        assert historical.stdout == changed.stdout.replace(
            "基准：HEAD", f"基准：{baseline}"
        ), historical.stdout
        print(pricing_only.stdout, end="")

    assert not temporary_root.exists(), temporary_root


def main():
    verify()
    print(
        "变更影响 CLI 冒烟检查通过：已验证默认与历史基线、暂存/未暂存/未跟踪变更、"
        "直接与间接依赖路径、无关模块排除及无变更成功退出。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
