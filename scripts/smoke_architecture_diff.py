#!/usr/bin/env python3
"""用真实 Git 提交端到端检查架构差异 CLI。"""

from __future__ import annotations

import os
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
MODULE_DIR = "中文包"
OLD_EDGE = ("中文包.入口", "中文包.读取器")
NEW_EDGE = ("中文包.入口", "中文包.格式器")
ADDED_MODULE = "中文包.新增模块"
DELETED_MODULE = "中文包.废弃模块"


def _run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    if result.returncode:
        output = (result.stdout + result.stderr).strip()
        raise RuntimeError(f"命令失败（{result.returncode}）：{command!r}\n{output}")
    return result


def _write(repo: Path, relative_path: str, content: str) -> None:
    destination = repo / relative_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(content, encoding="utf-8")


def _commit(repo: Path, label: str, tag: str) -> None:
    _run(["git", "add", "--all"], repo)
    _run(["git", "commit", "-m", label], repo)
    _run(["git", "tag", tag], repo)


def _create_repository(repo: Path) -> None:
    repo.mkdir()
    _run(["git", "init", "--quiet"], repo)
    _run(["git", "config", "user.name", "Architecture Smoke"], repo)
    _run(["git", "config", "user.email", "architecture-smoke@example.invalid"], repo)

    _write(repo, f"{MODULE_DIR}/__init__.py", "")
    _write(repo, f"{MODULE_DIR}/入口.py", "from . import 读取器\n\nENTRY = True\n")
    _write(repo, f"{MODULE_DIR}/读取器.py", "VALUE = 'read'\n")
    _write(repo, f"{MODULE_DIR}/格式器.py", "VALUE = 'format'\n")
    _write(repo, f"{MODULE_DIR}/废弃模块.py", "VALUE = 'legacy'\n")
    _write(repo, "README.md", "架构基线\n")
    _commit(repo, "架构基线", "v1-baseline")

    _write(repo, f"{MODULE_DIR}/入口.py", "from . import 格式器\n\nENTRY = True\n")
    (repo / f"{MODULE_DIR}/废弃模块.py").unlink()
    _write(repo, f"{MODULE_DIR}/新增模块.py", "VALUE = 'added'\n")
    _commit(repo, "更新模块关系", "v2-updated")

    _write(repo, "README.md", "架构说明更新；Python 模块图保持不变。\n")
    _commit(repo, "仅更新文档", "v3-docs-only")


def _run_diff(repo: Path, before: str, after: str, output: Path) -> str:
    result = _run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-m",
            "agent_architecture_lab.agent_comparison",
            "diff",
            "--repo",
            str(repo),
            "--before",
            before,
            "--after",
            after,
            "--output",
            str(output),
        ],
        ROOT,
    )
    if not output.is_file():
        raise RuntimeError(f"架构差异 CLI 没有生成报告文件：{output}")
    markdown = output.read_text(encoding="utf-8")
    if not result.stdout.strip() or not markdown.strip():
        raise RuntimeError("架构差异 CLI 没有输出终端信息或 Markdown 报告")
    return markdown


def _run_report_diff(temporary_root: Path) -> str:
    before_report = temporary_root / "版本前.json"
    after_report = temporary_root / "版本后.json"
    output = temporary_root / "报告输入差异.md"
    before_map = {
        "nodes": [
            {"id": "中文包.入口", "path": "中文包/入口.py"},
            {"id": "中文包.读取器", "path": "中文包/读取器.py"},
        ],
        "edges": [{"source": "中文包.入口", "target": "中文包.读取器"}],
    }
    after_map = {
        "nodes": [
            {"id": "中文包.入口", "path": "中文包/入口.py"},
            {"id": "中文包.格式器", "path": "中文包/格式器.py"},
        ],
        "edges": [{"source": "中文包.入口", "target": "中文包.格式器"}],
    }
    before_report.write_text(json.dumps(before_map, ensure_ascii=False), encoding="utf-8")
    after_report.write_text(json.dumps({"module_map": after_map}, ensure_ascii=False), encoding="utf-8")
    result = _run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-m",
            "agent_architecture_lab.agent_comparison",
            "diff",
            "--before-report",
            str(before_report),
            "--after-report",
            str(after_report),
            "--output",
            str(output),
        ],
        ROOT,
    )
    if not output.is_file():
        raise RuntimeError(f"报告输入模式没有生成 Markdown 文件：{output}")
    markdown = output.read_text(encoding="utf-8")
    if not result.stdout.strip() or not markdown.strip():
        raise RuntimeError("报告输入模式没有输出终端信息或 Markdown 报告")
    if str(before_report) not in markdown or str(after_report) not in markdown:
        raise RuntimeError("报告输入模式没有保留 before/after 报告标签")
    if "中文包.读取器" not in markdown or "中文包.格式器" not in markdown:
        raise RuntimeError("报告输入模式没有比较 module_map 中的有向关系")
    return markdown


def _check_changed_report(markdown: str) -> None:
    if "v1-baseline" not in markdown or "v2-updated" not in markdown:
        raise RuntimeError("差异报告没有保留 before/after 版本标签")

    if ADDED_MODULE not in markdown:
        raise RuntimeError(f"差异报告没有列出新增模块 {ADDED_MODULE}")
    if DELETED_MODULE not in markdown:
        raise RuntimeError(f"差异报告没有列出删除模块 {DELETED_MODULE}")

    old_edge = f"`{OLD_EDGE[0]}` → `{OLD_EDGE[1]}`"
    new_edge = f"`{NEW_EDGE[0]}` → `{NEW_EDGE[1]}`"
    if old_edge not in markdown or new_edge not in markdown:
        raise RuntimeError(f"关系差异没有同时记录旧、新有向边：{OLD_EDGE} -> {NEW_EDGE}")

    if "中文包/入口.py" not in markdown or "中文包.入口" not in markdown:
        raise RuntimeError("受影响模块详情缺少入口模块 ID 或 Unicode 文件路径")
    if "中文包/新增模块.py" not in markdown or "中文包/废弃模块.py" not in markdown:
        raise RuntimeError("差异报告没有保留新增、删除模块的 Unicode 文件路径")


def _check_unchanged_report(markdown: str) -> None:
    if "v2-updated" not in markdown or "v3-docs-only" not in markdown:
        raise RuntimeError("无变化报告没有保留 before/after 版本标签")
    expected_zero_counts = (
        "- 新增模块：0",
        "- 删除模块：0",
        "- 路径变更模块：0",
        "- 新增依赖关系：0",
        "- 删除依赖关系：0",
        "- 受影响模块：0",
    )
    if any(count not in markdown for count in expected_zero_counts):
        raise RuntimeError("仅文档提交的架构报告意外包含模块或关系变化")
    if "两个版本之间没有模块或依赖差异。" not in markdown:
        raise RuntimeError("无变化报告没有明确说明架构关系未变化")


def main() -> int:
    with TemporaryDirectory(
        prefix="architecture-diff-smoke-",
        dir=os.environ.get("TMPDIR") or None,
    ) as temporary:
        temporary_root = Path(temporary)
        repo = temporary_root / "中文架构仓库"
        _create_repository(repo)

        changed = _run_diff(repo, "v1-baseline", "v2-updated", temporary_root / "changed.md")
        _check_changed_report(changed)
        unchanged = _run_diff(repo, "v2-updated", "v3-docs-only", temporary_root / "unchanged.md")
        _check_unchanged_report(unchanged)
        _run_report_diff(temporary_root)

    print("架构差异端到端冒烟检查通过：Git 提交及 JSON 报告输入均已验证。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"架构提交差异冒烟检查失败：{error}") from None
