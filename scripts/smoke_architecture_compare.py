#!/usr/bin/env python3
"""通过安装后的命令行入口验证架构配置比较与架构图导出。"""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "examples" / "architecture_compare" / "baseline.json"
CURRENT = ROOT / "examples" / "architecture_compare" / "current.json"
DIAGRAM_CONFIG = ROOT / "examples" / "architecture_diagram" / "architecture.json"
DIAGRAM_MARKDOWN = ROOT / "examples" / "architecture_diagram" / "architecture.md"
EXPECTED_REPORT = ROOT / "examples" / "architecture_compare" / "expected-report.md"

EXPECTED_TERMINAL = """Agent 架构配置差异
变更状态：有架构变化
匹配规则：按 Agent 名称精确匹配；重命名会显示为移除和新增。

新增 Agent（1）：
  - 交付协调师：汇总复核结论并准备交付。

移除 Agent（1）：
  - 归档专员：保存已停用流程的历史记录。

角色/职责修改（1）：
  - 质量复核师：核对实现结果与需求是否一致。 → 核对实现结果、记录风险，并确认交付材料齐全。

新增显式交接（1）：
  - 任务执行师 → 需求分析师

移除显式交接（1）：
  - 需求分析师 → 任务执行师
"""

EXPECTED_UNCHANGED_TERMINAL = """Agent 架构配置差异
变更状态：没有架构变化
匹配规则：按 Agent 名称精确匹配；重命名会显示为移除和新增。

新增 Agent（0）：
  无。

移除 Agent（0）：
  无。

角色/职责修改（0）：
  无。

新增显式交接（0）：
  无。

移除显式交接（0）：
  无。

没有架构变化。
"""

EXPECTED_UNCHANGED_MARKDOWN = """# Agent 架构配置差异报告

- 变更状态：没有架构变化
- 匹配规则：按 Agent 名称精确匹配；重命名会显示为移除和新增。
- 交接关系仅比较配置中显式声明的单向 `can_handoff_to` 边。

## 新增 Agent

无。

## 移除 Agent

无。

## 角色/职责修改

无。

## 新增显式交接

无。

## 移除显式交接

无。

没有架构变化。
"""


def _display_command(command: list[str]) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline(command)
    return shlex.join(command)


def _run(command: list[str], cwd: Path, environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    print(f"COMMAND: {_display_command(command)}")
    print(f"CWD: {cwd}")
    failure = None
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        exit_code = "无退出码（命令执行超时）"
        stdout = error.stdout or ""
        stderr = error.stderr or ""
        failure = f"命令执行超过 {error.timeout} 秒，已停止等待。"
    except OSError as error:
        exit_code = "无退出码（命令未能启动）"
        stdout = ""
        stderr = ""
        failure = f"无法启动命令：{error}"
    else:
        exit_code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
    if isinstance(stdout, bytes):
        stdout = stdout.decode("utf-8", errors="replace")
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", errors="replace")
    print(f"EXIT CODE: {exit_code}")
    print("STDOUT:")
    print(stdout or "（空）", end="" if stdout.endswith("\n") else "\n")
    print("STDERR:")
    print(stderr or "（空）", end="" if stderr.endswith("\n") else "\n")
    if failure is not None:
        raise RuntimeError(failure)
    return completed


def _require_success(
    completed: subprocess.CompletedProcess[str], description: str
) -> None:
    if completed.returncode != 0:
        raise RuntimeError(
            f"{description}失败，退出码为 {completed.returncode}；"
            f"标准输出={completed.stdout!r}；标准错误={completed.stderr!r}"
        )


def _check_comparison(output: str, markdown_path: Path, expected_terminal: str,
                      expected_markdown: str) -> None:
    expected_output = expected_terminal + f"Markdown 报告：{markdown_path}\n"
    if output != expected_output:
        raise RuntimeError(
            f"安装后命令行入口的终端报告与预期差异不一致：\n{output}"
        )

    markdown = markdown_path.read_text(encoding="utf-8")
    print(f"生成的 Markdown 报告（{markdown_path}）：")
    print(markdown, end="" if markdown.endswith("\n") else "\n")
    if not markdown:
        print("（空）")
    if markdown != expected_markdown:
        raise RuntimeError(
            f"安装后命令行入口的 Markdown 报告与预期差异不一致：\n{markdown}"
        )

    unchanged_roles = (
        "拆解需求并形成任务清单。",
        "按任务清单完成实现。",
    )
    for role in unchanged_roles:
        if role in output or role in markdown:
            raise RuntimeError(f"未修改的职责被错误报告为变化：{role}")


def main() -> int:
    if not all(path.is_file() for path in (
        BASELINE, CURRENT, DIAGRAM_CONFIG, DIAGRAM_MARKDOWN, EXPECTED_REPORT
    )):
        raise RuntimeError("缺少架构配置比较或架构图导出所需的样例文件。")

    expected_markdown = EXPECTED_REPORT.read_text(encoding="utf-8")

    baseline_bytes = BASELINE.read_bytes()
    current_bytes = CURRENT.read_bytes()
    diagram_config_bytes = DIAGRAM_CONFIG.read_bytes()

    with TemporaryDirectory(prefix="architecture-config-compare-smoke-") as temporary:
        workspace = Path(temporary)
        virtual_environment = workspace / "venv"
        if os.name == "nt":
            python = virtual_environment / "Scripts" / "python.exe"
            cli = virtual_environment / "Scripts" / "agent-architecture.exe"
        else:
            python = virtual_environment / "bin" / "python"
            cli = virtual_environment / "bin" / "agent-architecture"

        environment = dict(
            os.environ,
            PYTHONUTF8="1",
            PYTHONIOENCODING="utf-8",
            PIP_CACHE_DIR=str(workspace / "pip-cache"),
            UV_CACHE_DIR=str(workspace / "uv-cache"),
        )
        environment.pop("PYTHONPATH", None)
        _require_success(
            _run([sys.executable, "-m", "venv", str(virtual_environment)], workspace, environment),
            "创建虚拟环境",
        )
        _require_success(
            _run(
                [str(python), "-m", "pip", "install", "--no-deps", str(ROOT)],
                workspace,
                environment,
            ),
            "安装本地包",
        )
        if not cli.is_file():
            raise RuntimeError(f"安装本地包后未生成正式命令行入口：{cli}")

        markdown_path = workspace / "comparison-report.md"
        comparison = _run(
            [
                str(cli),
                "compare",
                "--before",
                str(BASELINE),
                "--after",
                str(CURRENT),
                "--markdown-output",
                str(markdown_path),
            ],
            workspace,
            environment,
        )
        _require_success(comparison, "比较架构配置")
        if comparison.stderr:
            raise RuntimeError(f"比较架构配置时出现标准错误输出：{comparison.stderr!r}")
        _check_comparison(
            comparison.stdout,
            markdown_path,
            EXPECTED_TERMINAL,
            expected_markdown,
        )

        unchanged_markdown_path = workspace / "unchanged-comparison-report.md"
        unchanged_comparison = _run(
            [
                str(cli),
                "compare-architecture",
                "--before",
                str(BASELINE),
                "--after",
                str(BASELINE),
                "--markdown-output",
                str(unchanged_markdown_path),
            ],
            workspace,
            environment,
        )
        _require_success(unchanged_comparison, "比较相同架构配置")
        if unchanged_comparison.stderr:
            raise RuntimeError(
                "比较相同架构配置时出现标准错误输出："
                f"{unchanged_comparison.stderr!r}"
            )
        _check_comparison(
            unchanged_comparison.stdout,
            unchanged_markdown_path,
            EXPECTED_UNCHANGED_TERMINAL,
            EXPECTED_UNCHANGED_MARKDOWN,
        )

        diagram_output = workspace / "exports" / "architecture.md"
        export = _run(
            [
                str(cli),
                "export-architecture",
                "--config",
                str(DIAGRAM_CONFIG),
                "--output",
                str(diagram_output),
            ],
            workspace,
            environment,
        )
        _require_success(export, "导出架构图")
        expected_export_status = f"架构图已导出：{diagram_output}\n"
        if export.stdout != expected_export_status or export.stderr:
            raise RuntimeError(
                "既有 export-architecture 命令的输出发生变化："
                f"标准输出={export.stdout!r}；标准错误={export.stderr!r}"
            )
        if diagram_output.read_bytes() != DIAGRAM_MARKDOWN.read_bytes():
            raise RuntimeError("既有 export-architecture 命令的导出内容与样例不一致。")

    if BASELINE.read_bytes() != baseline_bytes or CURRENT.read_bytes() != current_bytes:
        raise RuntimeError("架构配置比较修改了输入样例文件。")
    if DIAGRAM_CONFIG.read_bytes() != diagram_config_bytes:
        raise RuntimeError("架构图导出修改了输入样例文件。")

    print("架构配置比较冒烟检查通过：已验证安装后的命令行入口。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"架构配置比较冒烟检查失败：{error}") from None
