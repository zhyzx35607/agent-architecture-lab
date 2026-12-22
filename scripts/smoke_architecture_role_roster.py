#!/usr/bin/env python3
"""通过安装后的正式命令行入口验证 Agent 职责清单导出。"""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "examples" / "role_roster" / "architecture.json"
EXPECTED_MARKDOWN = ROOT / "examples" / "role_roster" / "role-roster.md"
EXPECTED_ROWS = (
    "| 需求分析师 | 梳理用户目标与验收标准，并记录待确认问题。 |",
    "| 实现工程师 | 根据需求完成实现，向测试工程师交付可验证产物。 |",
    "| 测试工程师 | 验证实现质量，记录风险并准备回归结论。 |",
    "| 发布协调员 | 未提供职责 |",
)


def _display_command(command: list[str]) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline(command)
    return shlex.join(command)


def _run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"无法执行 {_display_command(command)}：{error}") from None
    if completed.returncode:
        raise RuntimeError(
            f"命令退出码为 {completed.returncode}：{_display_command(command)}；"
            f"标准错误={completed.stderr!r}"
        )
    return completed


def main() -> int:
    if not CONFIG.is_file() or not EXPECTED_MARKDOWN.is_file():
        raise RuntimeError("缺少职责清单样例配置或 Markdown 文件。")

    expected = EXPECTED_MARKDOWN.read_text(encoding="utf-8")
    if not all(row in expected for row in EXPECTED_ROWS):
        raise RuntimeError("职责清单 Markdown 未包含所有样例角色与职责。")

    original_config = CONFIG.read_bytes()
    with TemporaryDirectory(prefix="architecture-role-roster-smoke-") as temporary:
        workspace = Path(temporary)
        cli = shutil.which("agent-architecture")
        if cli is None:
            raise RuntimeError("当前环境中找不到已安装的 agent-architecture 命令。")

        command = [cli, "export-role-roster", "--config", str(CONFIG)]
        stdout_export = _run(command, workspace)
        expected_status = "职责清单已导出到标准输出。\n"
        if stdout_export.stdout != expected or stdout_export.stderr != expected_status:
            raise RuntimeError(
                "标准输出导出与样例不一致，或成功状态未写入标准错误。"
            )

        output_path = workspace / "nested" / "role-roster.md"
        file_export = _run(
            [*command, "--output", str(output_path)], workspace
        )
        if file_export.stdout != f"职责清单已导出：{output_path}\n":
            raise RuntimeError("文件导出未报告预期的输出路径。")
        if file_export.stderr or output_path.read_text(encoding="utf-8") != expected:
            raise RuntimeError("文件导出与样例 Markdown 不一致。")

    if CONFIG.read_bytes() != original_config:
        raise RuntimeError("职责清单导出修改了输入配置。")

    print("Agent 职责清单 smoke test 通过：标准输出、文件导出和空职责占位符均已验证。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as error:
        raise SystemExit(f"Agent 职责清单 smoke test 失败：{error}") from None
