#!/usr/bin/env python3
"""Check saved-run fixtures through the installed, offline comparison CLI."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "run_comparison"
PAIRS = (
    ("有差异", "baseline", "current"),
    ("无差异", "identical-before", "identical-after"),
    ("耗时缺失", "missing-elapsed-before", "missing-elapsed-after"),
)
GUARD_SOURCE = '''import os
import sys

def deny_execution(event):
    with open(os.environ["AGENT_RUN_SMOKE_VIOLATIONS"], "a", encoding="utf-8") as output:
        output.write(event + "\\n")
    raise RuntimeError("已保存记录比较不得执行 Agent、联网或启动额外进程：" + event)

def check_audit(event, arguments):
    if event.startswith("socket.") or event in {"subprocess.Popen", "os.system", "os.posix_spawn", "os.exec"}:
        deny_execution(event)

def check_profile(frame, event, argument):
    if event == "call" and frame.f_globals.get("__name__") == "agent_architecture_lab.agent_comparison.core":
        if frame.f_code.co_name == "run_comparison":
            deny_execution("run_comparison")

sys.addaudithook(check_audit)
sys.setprofile(check_profile)
with open(os.environ["AGENT_RUN_SMOKE_GUARD_READY"], "w", encoding="utf-8") as output:
    output.write("network-and-agent-guards-ready\\n")
'''


def _installed_cli() -> str:
    executable_name = "agent-architecture.exe" if os.name == "nt" else "agent-architecture"
    sibling = Path(sys.executable).parent / executable_name
    if sibling.is_file():
        return str(sibling)
    executable = shutil.which("agent-architecture")
    if executable:
        return executable
    raise RuntimeError("未找到已安装的 agent-architecture；请先在当前 Python 环境安装项目。")


def _require_text(output: str, *expected_values: str) -> None:
    for expected in expected_values:
        if expected not in output:
            raise RuntimeError(f"报告缺少预期内容：{expected}\n{output}")


def _snapshot() -> dict[Path, tuple[bytes, str]]:
    snapshots = {}
    for _, before, after in PAIRS:
        for identifier in (before, after):
            path = FIXTURES / f"{identifier}.json"
            raw = path.read_bytes()
            record = json.loads(raw)
            if record.get("version") != 1 or record.get("id") != identifier:
                raise RuntimeError(f"样例的记录版本或 ID 无效：{path.name}")
            for agent in record["agents"]:
                if agent["events"] != agent["trace"]["events"]:
                    raise RuntimeError(f"样例的事件镜像不一致：{path.name}")
            snapshots[path] = (raw, hashlib.sha256(raw).hexdigest())
    return snapshots


def _verify_unchanged(snapshots: dict[Path, tuple[bytes, str]]) -> None:
    for path, (raw_before, hash_before) in snapshots.items():
        raw_after = path.read_bytes()
        hash_after = hashlib.sha256(raw_after).hexdigest()
        if raw_after != raw_before or hash_after != hash_before:
            raise RuntimeError(f"比较修改了输入记录：{path.name}")
        print(f"输入未变：{path.name} SHA-256={hash_after}")


def _run_cli(cli: str, arguments: list[str], directory: Path) -> str:
    ready = directory / "guard-ready.txt"
    violations = directory / "guard-violations.txt"
    ready.unlink(missing_ok=True)
    violations.unlink(missing_ok=True)
    environment = dict(os.environ)
    environment.update({
        "PYTHONPATH": str(directory / "guard"),
        "PYTHONUTF8": "1",
        "AGENT_RUN_SMOKE_GUARD_READY": str(ready),
        "AGENT_RUN_SMOKE_VIOLATIONS": str(violations),
    })
    result = subprocess.run(
        [cli, "compare-runs", *arguments],
        cwd=directory,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    if not ready.is_file() or ready.read_text(encoding="utf-8") != "network-and-agent-guards-ready\n":
        raise RuntimeError("CLI 子进程未加载禁止 Agent 执行和联网的检查。")
    if violations.exists():
        raise RuntimeError(f"CLI 尝试了禁止的执行：{violations.read_text(encoding='utf-8')}")
    if result.returncode or result.stderr:
        raise RuntimeError(
            f"正式 CLI 比较失败（退出码 {result.returncode}）：\n{result.stdout}{result.stderr}"
        )
    _require_text(result.stdout, "# 已保存记录比较", "不重新运行 Agent 或执行工具")
    return result.stdout


def _agent_section(report: str, name: str) -> str:
    heading = f"## Agent：{name}（"
    _require_text(report, heading)
    return report.split(heading, 1)[1].split("\n## Agent：", 1)[0]


def _verify_calls(section: str, label: str, expected: list[str]) -> None:
    heading = f"#### {label}工具调用"
    _require_text(section, heading)
    block = re.split(r"(?m)^#{1,4} ", section.split(heading, 1)[1], maxsplit=1)[0]
    calls = re.findall(r"(?m)^(\d+)\. `([^`]+)` — 参数：", block)
    expected_calls = [(str(position), tool) for position, tool in enumerate(expected, 1)]
    if calls != expected_calls:
        raise RuntimeError(f"{label}工具调用次数、顺序或重复调用不符：{calls!r} != {expected_calls!r}")


def _verify_changed(report: str) -> None:
    section = _agent_section(report, "code_scout")
    _require_text(
        section,
        "最终回答（不同）",
        "初步结论：需补充文档目录中的两处说明。",
        "复核结论：两处说明已补齐，可以交付。",
        "调用总数：基线 4 次，当前 3 次（变化 -1）",
        "`read_file` 次数：2 → 1（-1）",
        "工具名称序列：不同",
        "共有调用的相对顺序：有变化",
        "`read_file` 第 2 次调用，位置 4",
        "基线耗时：2.5 秒",
        "当前耗时：1.25 秒",
        "耗时差值（当前 − 基线）：-1.25 秒",
    )
    _verify_calls(section, "基线", ["list_files", "read_file", "search_text", "read_file"])
    _verify_calls(section, "当前", ["search_text", "read_file", "list_files"])
    unchanged = _agent_section(report, "architecture_mapper")
    _require_text(unchanged, "最终回答（相同）", "调用总数：基线 1 次，当前 1 次（变化 +0）")
    _verify_calls(unchanged, "基线", ["list_files"])
    _verify_calls(unchanged, "当前", ["list_files"])


def _verify_identical(report: str) -> None:
    for name in ("code_scout", "architecture_mapper"):
        section = _agent_section(report, name)
        _require_text(
            section,
            "最终回答（相同）",
            "工具名称序列：相同",
            "共有调用的相对顺序：未变化",
            "新增调用：无。",
            "移除调用：无。",
            "耗时差值（当前 − 基线）：+0 秒",
        )
        expected = ["read_file", "read_file"] if name == "code_scout" else []
        count = len(expected)
        _require_text(section, f"调用总数：基线 {count} 次，当前 {count} 次（变化 +0）")
        _verify_calls(section, "基线", expected)
        _verify_calls(section, "当前", expected)
    _require_text(report, "一致结论：脱敏清单内容完整，无需修改。", "一致结构：文档边界清晰，没有额外依赖。")


def _verify_missing_elapsed(report: str) -> None:
    section = _agent_section(report, "code_scout")
    _require_text(
        section,
        "最终回答（相同）",
        "缺失指标样例：文档内容已核对。",
        "调用总数：基线 1 次，当前 1 次（变化 +0）",
        "耗时（不可比较",
        "基线耗时：1.5 秒",
        "当前耗时：未记录有效耗时",
        "耗时不可比较：",
    )
    if "耗时差值" in section:
        raise RuntimeError("耗时缺失时不应生成数值差值。")
    _verify_calls(section, "基线", ["read_file"])
    _verify_calls(section, "当前", ["read_file"])
    _require_text(_agent_section(report, "architecture_mapper"), "耗时差值（当前 − 基线）：+0 秒")


def main() -> int:
    try:
        cli = _installed_cli()
        snapshots = _snapshot()
        print(f"已保存记录比较：使用正式安装入口 {cli}")
        try:
            with tempfile.TemporaryDirectory(prefix="saved-agent-run-smoke-") as temporary:
                directory = Path(temporary)
                guard = directory / "guard"
                guard.mkdir()
                (guard / "sitecustomize.py").write_text(GUARD_SOURCE, encoding="utf-8")
                runs_dir = directory / "runs"
                runs_dir.mkdir()
                temporary_snapshots = {}
                for source, (raw, _) in snapshots.items():
                    copied_path = runs_dir / source.name
                    shutil.copyfile(source, copied_path)
                    temporary_snapshots[copied_path] = (raw, hashlib.sha256(raw).hexdigest())
                validators = (_verify_changed, _verify_identical, _verify_missing_elapsed)
                for (label, before, after), verify in zip(PAIRS, validators):
                    report_path = directory / f"{before}-comparison.md"
                    output = _run_cli(cli, [
                        "--before", before,
                        "--after", after,
                        "--runs-dir", str(runs_dir),
                        "--markdown-output", str(report_path),
                    ], directory)
                    report = report_path.read_text(encoding="utf-8")
                    _require_text(output, report)
                    verify(output)
                    verify(report)
                    print(f"\n已保存记录比较 · 场景：{label}\n{output}", end="")
                path_output = _run_cli(cli, [
                    "--before", str(runs_dir / "baseline.json"),
                    "--after", str(runs_dir / "current.json"),
                ], directory)
                _verify_changed(path_output)
                _verify_unchanged(temporary_snapshots)
        finally:
            _verify_unchanged(snapshots)
    except (OSError, RuntimeError, UnicodeError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"已保存记录比较冒烟失败：{error}", file=sys.stderr)
        return 1
    print("\n已保存记录比较冒烟通过：三组结果、路径/ID 输入、Markdown 与输入不变均已验证。")
    print("已断言未执行 Agent、未尝试网络连接或额外子进程，不请求模型。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
