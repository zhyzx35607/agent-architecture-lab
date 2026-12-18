"""Run and export a local agent comparison."""

import argparse
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile
import tempfile

from .core import export_mermaid, load_personas, run_comparison, write_report
from agent_architecture_lab.module_diff import (
    compare_module_maps,
    export_module_diff_markdown,
)
from agent_architecture_lab.module_map import analyze_modules


def _load_module_map(report_path):
    try:
        report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 报告格式无效：{report_path}（{exc}）") from exc
    if not isinstance(report, dict):
        raise ValueError(f"JSON 报告必须是对象：{report_path}")
    module_map = report.get("module_map", report)
    if not isinstance(module_map, dict):
        raise ValueError(f"JSON 报告不包含有效的 module_map：{report_path}")
    return module_map


def _resolve_commit(repo, revision):
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--end-of-options",
         f"{revision}^{{commit}}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        details = result.stderr.strip()
        raise ValueError(f"无法解析 Git 提交“{revision}”" + (f"：{details}" if details else ""))
    return result.stdout.strip()


def _extract_python_files(archive, destination):
    for member in archive.getmembers():
        if not member.isfile() or not member.name.endswith(".py"):
            continue
        relative_path = PurePosixPath(member.name)
        if relative_path.is_absolute() or not relative_path.parts or ".." in relative_path.parts:
            raise ValueError("Git 快照包含不安全的文件路径")
        target = destination.joinpath(*relative_path.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        source = archive.extractfile(member)
        if source is None:
            continue
        with source, target.open("wb") as output:
            output.write(source.read())


def _analyze_git_commit(repo, revision):
    commit = _resolve_commit(repo, revision)
    with tempfile.TemporaryDirectory(
        prefix="agent-module-diff-", dir=tempfile.gettempdir()
    ) as directory:
        snapshot = Path(directory)
        with tempfile.TemporaryFile() as archive_file:
            result = subprocess.run(
                ["git", "-C", str(repo), "archive", "--format=tar", commit],
                stdout=archive_file,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if result.returncode:
                details = result.stderr.strip()
                raise ValueError(
                    f"无法导出 Git 提交“{revision}”" + (f"：{details}" if details else "")
                )
            archive_file.seek(0)
            with tarfile.open(fileobj=archive_file, mode="r:") as archive:
                _extract_python_files(archive, snapshot)
        return analyze_modules(snapshot), f"{revision} ({commit[:12]})"


def _run_diff(args, parser):
    git_options = (args.repo, args.before, args.after)
    report_options = (args.before_report, args.after_report)
    use_git = any(value is not None for value in git_options)
    use_reports = any(value is not None for value in report_options)
    if use_git == use_reports:
        parser.error(
            "请提供两种输入之一：--repo/--before/--after，或 --before-report/--after-report。"
        )
    if use_git and not all(value is not None for value in git_options):
        parser.error("Git 模式必须同时提供 --repo、--before 和 --after。")
    if use_reports and not all(value is not None for value in report_options):
        parser.error("报告模式必须同时提供 --before-report 和 --after-report。")

    try:
        if use_git:
            repo = args.repo.expanduser().resolve(strict=True)
            if not repo.is_dir():
                raise ValueError(f"Git 仓库路径不是目录：{repo}")
            before_map, before_version = _analyze_git_commit(repo, args.before)
            after_map, after_version = _analyze_git_commit(repo, args.after)
        else:
            before_map = _load_module_map(args.before_report)
            after_map = _load_module_map(args.after_report)
            before_version = str(args.before_report)
            after_version = str(args.after_report)
        report = compare_module_maps(
            before_map,
            after_map,
            before_label=before_version,
            after_label=after_version,
        )
        markdown = export_module_diff_markdown(report)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(markdown, encoding="utf-8", newline="\n")
            print(f"模块差异报告已写入：{args.output}")
        else:
            print(markdown, end="" if markdown.endswith("\n") else "\n")
    except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError) as exc:
        print(f"模块差异比较失败：{exc}", file=sys.stderr)
        return 2
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="运行本地 Agent 比较并导出项目模块关系图")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("personas", help="列出已配置的人设")
    run = subparsers.add_parser("run", help="在本地项目上运行所选人设")
    run.add_argument("--task", required=True, help="比较任务")
    run.add_argument("--personas", nargs="+", required=True, help="至少两个已配置的人设")
    run.add_argument("--context", help="共享上下文")
    run.add_argument("--context-file", type=Path, help="从文件读取共享上下文")
    run.add_argument("--workspace", type=Path, default=Path.cwd(), help="要分析的本地项目目录")
    run.add_argument("--timeout", type=float, default=30, help="每个人设的超时秒数")
    run.add_argument("--max-tool-calls", type=int, default=10, help="每个人设的工具调用上限")
    run.add_argument("--output-dir", type=Path, default=Path("comparison-runs"), help="报告输出目录")
    run.add_argument("--mermaid-output", type=Path,
                     help="将按顶层模块分组的 Python 依赖图导出到 Mermaid 文件")
    run.add_argument("--json", action="store_true", help="以 JSON 输出完整报告")
    diff = subparsers.add_parser("diff", help="比较两个版本的 Python 模块关系图")
    diff.add_argument("--repo", type=Path, help="本地 Git 仓库路径")
    diff.add_argument("--before", help="Git 基准提交")
    diff.add_argument("--after", help="Git 目标提交")
    diff.add_argument("--before-report", type=Path, help="基准 JSON 分析报告或模块图")
    diff.add_argument("--after-report", type=Path, help="目标 JSON 分析报告或模块图")
    diff.add_argument("--output", type=Path, help="Markdown 报告输出路径；默认输出到标准输出")
    args = parser.parse_args(argv)
    if args.command == "personas":
        print(json.dumps([{key: persona[key] for key in ("name", "description")}
                          for persona in load_personas()], ensure_ascii=False, indent=2))
        return 0
    if args.command == "diff":
        return _run_diff(args, parser)
    if args.context is not None and args.context_file is not None:
        parser.error("不能同时使用 --context 和 --context-file，请选择其中一个。")
    try:
        context = args.context_file.read_text(encoding="utf-8") if args.context_file else args.context
        report = run_comparison(
            args.task,
            args.personas,
            context=context,
            timeout=args.timeout,
            max_tool_calls=args.max_tool_calls,
            workspace=args.workspace,
            output_dir=args.output_dir,
        )
        json_path, markdown_path = write_report(report, args.output_dir)
        mermaid_path = None
        if args.mermaid_output:
            mermaid_path = args.mermaid_output
            mermaid_path.parent.mkdir(parents=True, exist_ok=True)
            mermaid_path.write_text(export_mermaid(report["module_map"]), encoding="utf-8",
                                    newline="\n")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"比较失败：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"比较报告 {report['id']} · {len(report['agents'])} 个人设")
        for agent in report["agents"]:
            print(f"\n{agent['name']} · {agent['status']} · {agent['elapsed_seconds']:.3f} 秒")
            print(agent["answer"] or agent.get("error", "暂无回答。"))
            tool_events = [event for event in agent["events"] if event["kind"] == "tool_call"]
            print("工具活动：")
            if tool_events:
                for event in tool_events:
                    data = event["data"]
                    print(f"  {data.get('name', 'tool')} · {event['label']}")
                    print("  " + json.dumps(
                        {key: data[key] for key in ("arguments", "result") if key in data},
                        ensure_ascii=False,
                    ))
            else:
                print("  无工具调用。")
            print("生成文件：")
            if agent["artifacts"]:
                for artifact in agent["artifacts"]:
                    print(f"  {artifact['path']}")
            else:
                print("  无生成文件。")
        module_map = report["module_map"]
        print(f"\n模块关系图：{len(module_map['nodes'])} 个模块，{len(module_map['edges'])} 条本地导入关系")
        if not module_map["nodes"]:
            print("未发现可分析的 Python 模块。")
        elif not module_map["edges"]:
            print("未发现项目内 Python 模块导入关系。")
        print(f"JSON 报告：{json_path}")
        print(f"Markdown 报告：{markdown_path}")
        if mermaid_path:
            print(f"Mermaid 模块关系图：{mermaid_path}")
    return 0 if all(agent["status"] == "complete" for agent in report["agents"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
