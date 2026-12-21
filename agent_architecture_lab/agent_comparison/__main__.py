"""Run and export a local agent comparison."""

import argparse
import json
from pathlib import Path
import sys

from agent_architecture_lab.module_map import (
    analyze_change_impact,
    analyze_modules,
    compare_dependency_architectures,
    export_dependency_cycle_markdown,
    find_dependency_path,
    rank_coupling_hotspots,
)

from .core import export_mermaid, load_personas, run_comparison, write_report


class ChineseHelpFormatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        if prefix is None:
            prefix = "用法："
        return super().add_usage(usage, actions, groups, prefix)

    def start_section(self, heading):
        if heading == "options":
            heading = "选项"
        elif heading == "positional arguments":
            heading = "位置参数"
        super().start_section(heading)


class ChineseArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        self._safe_errors = kwargs.pop("safe_errors", False)
        self._safe_error_label = kwargs.pop("safe_error_label", "架构导出失败")
        kwargs.setdefault("add_help", False)
        kwargs.setdefault("formatter_class", ChineseHelpFormatter)
        super().__init__(*args, **kwargs)
        self.add_argument(
            "-h", "--help", action="help", help="显示此帮助信息并退出"
        )

    def format_usage(self):
        return super().format_usage().replace("usage:", "用法：", 1)

    def error(self, message):
        if self._safe_errors:
            self.print_usage(sys.stderr)
            self.exit(
                2,
                f"{self._safe_error_label}：命令行参数无效，请使用 --help 查看用法。\n",
            )
        super().error(message)


def _positive_int(value):
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("必须是正整数") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("必须是正整数")
    return parsed


def _dependency_value(row, key, fallback=None):
    value = row.get(key) if isinstance(row, dict) else None
    if value is None and fallback is not None and isinstance(row, dict):
        value = row.get(fallback)
    return value


def _dependency_label(row, endpoint):
    value = _dependency_value(row, endpoint)
    return value if isinstance(value, str) and value else "未知模块"


def _dependency_path(row, endpoint):
    value = _dependency_value(row, f"{endpoint}_path")
    if isinstance(value, str) and value:
        return value
    value = _dependency_value(row, "path")
    return value if isinstance(value, str) and value else "未知路径"


def _dependency_line(row):
    value = _dependency_value(row, "line")
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else "未知行"


def _render_dependency_rows(title, rows):
    rows = rows if isinstance(rows, list) else []
    lines = [f"{title}（{len(rows)}）："]
    if not rows:
        lines.append("  无。")
        return lines
    for row in rows:
        source = _dependency_label(row, "source")
        target = _dependency_label(row, "target")
        source_path = _dependency_path(row, "source")
        target_path = _dependency_path(row, "target")
        line = _dependency_line(row)
        lines.append(
            f"  - {source}（源相对路径：{source_path}） → {target}"
            f"（目标相对路径：{target_path}）；导入位置：{source_path}:{line}"
        )
    return lines


def _cycle_modules(cycle):
    modules = cycle.get("modules") if isinstance(cycle, dict) else None
    if isinstance(modules, list):
        return [str(module) for module in modules]
    path = cycle.get("path") if isinstance(cycle, dict) else None
    if isinstance(path, list):
        return [str(module) for module in path[:-1]]
    return []


def _cycle_path(cycle):
    path = cycle.get("path") if isinstance(cycle, dict) else None
    if isinstance(path, list) and path:
        return [str(module) for module in path]
    modules = _cycle_modules(cycle)
    return [*modules, modules[0]] if modules else []


def _render_cycle_rows(title, cycles):
    cycles = cycles if isinstance(cycles, list) else []
    lines = [f"{title}（{len(cycles)}）："]
    if not cycles:
        lines.append("  无。")
        return lines
    for index, cycle in enumerate(cycles, start=1):
        modules = _cycle_modules(cycle)
        path = _cycle_path(cycle)
        lines.append(f"  - 循环 {index} 成员模块：{'、'.join(modules) or '未知'}")
        if path:
            lines.append(f"    代表闭环路径：{' → '.join(path)}")
        edges = cycle.get("edges") if isinstance(cycle, dict) else None
        if isinstance(edges, list) and edges:
            lines.append("    闭环导入位置：")
            for edge in edges:
                source = _dependency_label(edge, "source")
                target = _dependency_label(edge, "target")
                edge_path = _dependency_path(edge, "source")
                line = _dependency_line(edge)
                lines.append(f"      - {edge_path}:{line}：{source} → {target}")
    return lines


def _render_dependency_diff(result):
    before = result.get("before") if isinstance(result, dict) else None
    after = result.get("after") if isinstance(result, dict) else None
    before_display = result.get("before_root", before) if isinstance(result, dict) else None
    after_display = result.get("after_root", after) if isinstance(result, dict) else None
    has_changes = bool(result.get("has_changes")) if isinstance(result, dict) else False
    lines = [
        "# 架构依赖变更报告",
        "",
        f"- 基线目录：{before_display or '未知'}",
        f"- 当前目录：{after_display or '未知'}",
        f"- 变更状态：{'有架构变化' if has_changes else '没有架构变化'}",
        "",
    ]
    lines.extend(_render_dependency_rows("新增依赖", result.get("added_dependencies", [])))
    lines.append("")
    lines.extend(_render_dependency_rows("移除依赖", result.get("removed_dependencies", [])))
    lines.append("")
    lines.extend(_render_cycle_rows("新增循环依赖", result.get("added_cycles", [])))
    lines.append("")
    lines.extend(_render_cycle_rows("已消除循环依赖", result.get("removed_cycles", [])))
    if not has_changes:
        lines.extend(("", "没有架构变化。"))
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = ChineseArgumentParser(
        description="运行本地 Agent 比较并导出项目模块关系图",
        safe_errors=bool(argv and argv[0] in {"export-architecture", "compare-architecture"}),
        safe_error_label=(
            "架构比较失败"
            if argv and argv[0] == "compare-architecture"
            else "架构导出失败"
        ),
    )
    subparsers = parser.add_subparsers(
        dest="command", required=True, parser_class=ChineseArgumentParser
    )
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
    export_mermaid_command = subparsers.add_parser(
        "export-mermaid",
        aliases=["mermaid"],
        help="直接扫描本地项目并导出 Mermaid 模块关系图",
    )
    export_mermaid_command.add_argument(
        "--workspace", type=Path, default=Path.cwd(),
        help="要扫描的本地项目目录",
    )
    export_mermaid_command.add_argument(
        "--output", type=Path,
        help="Mermaid 输出文件（默认输出到 stdout）",
    )
    export_architecture_command = subparsers.add_parser(
        "export-architecture",
        help="从 JSON 配置导出 Agent 架构图",
        description="读取显式 JSON 配置并导出包含 Mermaid 架构图的 Markdown。",
        safe_errors=True,
    )
    export_architecture_command.add_argument(
        "--config", type=Path, required=True, help="Agent 架构 JSON 配置文件",
    )
    export_architecture_command.add_argument(
        "--output", type=Path, help="Markdown 输出文件（默认输出到标准输出）",
    )
    compare_architecture_command = subparsers.add_parser(
        "compare-architecture",
        help="比较两个 Agent 架构 JSON 配置",
        description="离线比较 Agent 名称、角色职责和显式单向交接关系。",
        safe_errors=True,
        safe_error_label="架构比较失败",
    )
    compare_architecture_command.add_argument(
        "--before", type=Path, required=True, help="架构基线 JSON 配置文件",
    )
    compare_architecture_command.add_argument(
        "--after", type=Path, required=True, help="当前架构 JSON 配置文件",
    )
    compare_architecture_command.add_argument(
        "--markdown-output", type=Path,
        help="将完整的中文差异报告写入 Markdown 文件",
    )
    hotspots = subparsers.add_parser("hotspots", help="分析本地项目的模块耦合热点")
    hotspots.add_argument("--workspace", type=Path, default=Path.cwd(),
                          help="要分析的本地项目目录")
    hotspots.add_argument("--limit", type=_positive_int, default=10,
                          help="显示的热点数量，必须为正整数")
    hotspots.add_argument("--markdown-output", type=Path,
                          help="将热点表格写入 Markdown 文件")
    change_impact = subparsers.add_parser(
        "change-impact", help="分析 Git 变更直接影响的模块及下游依赖"
    )
    change_impact.add_argument(
        "--workspace", type=Path, default=Path.cwd(), help="要分析的本地项目目录"
    )
    change_impact.add_argument(
        "--base", default="HEAD", help="用于比较变更的 Git 基准（默认：HEAD）"
    )
    cycles = subparsers.add_parser(
        "cycles", help="按循环组报告依赖闭环、代表路径和导入位置"
    )
    cycles.add_argument("--workspace", type=Path, default=Path.cwd(),
                         help="要分析的本地项目目录")
    cycles.add_argument("--markdown-output", type=Path,
                        help="将同一份循环依赖报告写入 Markdown 文件")
    path = subparsers.add_parser("path", help="查询本地项目中的模块依赖路径")
    path.add_argument("--workspace", type=Path, default=Path.cwd(),
                      help="要分析的本地项目目录")
    path.add_argument("--start", required=True, help="起点模块 ID")
    path.add_argument("--end", required=True, help="终点模块 ID")
    dependency_diff = subparsers.add_parser(
        "dependency-diff",
        aliases=["compare-dependencies"],
        help="比较两个本地项目目录的架构依赖变化",
    )
    dependency_diff.add_argument(
        "--before", type=Path, required=True, help="架构基线目录"
    )
    dependency_diff.add_argument(
        "--after", type=Path, required=True, help="当前架构目录"
    )
    dependency_diff.add_argument(
        "--markdown-output", type=Path, help="将可读的依赖变化报告写入 Markdown 文件"
    )
    args = parser.parse_args(argv)
    if args.command == "personas":
        print(json.dumps([{key: persona[key] for key in ("name", "description")}
                          for persona in load_personas()], ensure_ascii=False, indent=2))
        return 0
    if args.command == "export-architecture":
        from agent_architecture_lab.architecture_diagram import (
            load_architecture,
            render_architecture_markdown,
        )

        try:
            markdown = render_architecture_markdown(load_architecture(args.config))
            if args.output:
                if args.config.resolve() == args.output.resolve() or (
                    args.output.exists() and args.config.samefile(args.output)
                ):
                    print("架构导出失败：输出文件不能覆盖输入配置。", file=sys.stderr)
                    return 2
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(markdown, encoding="utf-8", newline="\n")
                print(f"架构图已导出：{args.output}")
            else:
                sys.stdout.write(markdown)
                print("架构图已导出到标准输出。", file=sys.stderr)
        except (OSError, ValueError, RuntimeError):
            print(
                "架构导出失败：请检查架构 JSON 配置、文件路径及读写权限。",
                file=sys.stderr,
            )
            return 2
        return 0
    if args.command == "compare-architecture":
        from agent_architecture_lab.architecture_compare import (
            compare_architecture_configs,
            render_architecture_comparison_markdown,
            render_architecture_comparison_terminal,
        )

        try:
            report = compare_architecture_configs(args.before, args.after)
            terminal = render_architecture_comparison_terminal(report)
            if args.markdown_output:
                output = args.markdown_output
                if any(
                    source.resolve() == output.resolve()
                    or (output.exists() and source.samefile(output))
                    for source in (args.before, args.after)
                ):
                    print(
                        "架构比较失败：Markdown 输出文件不能覆盖输入配置。",
                        file=sys.stderr,
                    )
                    return 2
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(
                    render_architecture_comparison_markdown(report),
                    encoding="utf-8",
                    newline="\n",
                )
            sys.stdout.write(terminal)
            if args.markdown_output:
                print(f"Markdown 报告：{args.markdown_output}")
        except (OSError, ValueError, RuntimeError):
            print(
                "架构比较失败：请检查架构 JSON 配置、文件路径及读写权限。",
                file=sys.stderr,
            )
            return 2
        return 0
    if args.command in {"export-mermaid", "mermaid"}:
        try:
            if args.workspace.is_symlink() or not args.workspace.is_dir():
                raise ValueError(
                    f"工作区必须是存在的普通目录（不接受符号链接）：{args.workspace}"
                )
            graph = export_mermaid(analyze_modules(args.workspace))
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(graph, encoding="utf-8", newline="\n")
            else:
                sys.stdout.write(graph)
        except (OSError, ValueError) as exc:
            print(f"Mermaid 导出失败：{exc}", file=sys.stderr)
            return 2
        return 0
    if args.command == "hotspots":
        try:
            rows = list(rank_coupling_hotspots(
                analyze_modules(args.workspace), limit=args.limit
            ))
            table = [
                "| 排名 | 模块路径 | 被依赖模块数 | 依赖模块数 | 总关联数 |",
                "| ---: | --- | ---: | ---: | ---: |",
            ]
            for index, row in enumerate(rows, start=1):
                path = row["path"].replace("|", "\\|")
                table.append(
                    f"| {index} | {path} | {row['depended_on_by']} | "
                    f"{row['dependencies']} | {row['total_associations']} |"
                )
            if not rows:
                table.append("|  | 未发现可分析的 Python 模块。 |  |  |  |")
            print("模块耦合热点")
            print("\n".join(table))
            if args.markdown_output:
                args.markdown_output.parent.mkdir(parents=True, exist_ok=True)
                args.markdown_output.write_text(
                    "# 模块耦合热点\n\n" + "\n".join(table) + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
                print(f"Markdown 报告：{args.markdown_output}")
        except (OSError, ValueError) as exc:
            print(f"热点分析失败：{exc}", file=sys.stderr)
            return 2
        return 0
    if args.command == "change-impact":
        try:
            if args.workspace.is_symlink() or not args.workspace.is_dir():
                raise ValueError(
                    f"工作区必须是存在的普通目录（不接受符号链接）：{args.workspace}"
                )
            result = analyze_change_impact(args.workspace, base=args.base)
        except (OSError, ValueError) as exc:
            print(f"变更影响分析失败：{exc}", file=sys.stderr)
            return 2

        changed_modules = result["changed_modules"]
        affected_modules = result["affected_modules"]
        print(f"变更影响分析（基准：{args.base}）")
        if not changed_modules:
            print("无变化：未发现直接变更模块。")
        else:
            print(f"直接变更模块（{len(changed_modules)}）：")
            for module in changed_modules:
                print(f"  - {module['id']}；源相对路径：{module['path']}")

        if not affected_modules:
            print("下游受影响模块（0）：无。")
        else:
            print(f"下游受影响模块（{len(affected_modules)}）：")
            for module in affected_modules:
                print(f"  - {module['id']}；源相对路径：{module['path']}")
                dependency_path = " → ".join(module["dependency_path"])
                impact_kind = "直接影响" if len(module["dependency_path"]) == 2 else "间接影响"
                print(f"    影响类型：{impact_kind}")
                print(f"    依赖路径：{dependency_path}")
        return 0
    if args.command == "path":
        try:
            if args.workspace.is_symlink() or not args.workspace.is_dir():
                raise ValueError(
                    f"工作区必须是存在的普通目录（不接受符号链接）：{args.workspace}"
                )
            module_map = analyze_modules(args.workspace)
            result = find_dependency_path(module_map, args.start, args.end)
        except (OSError, ValueError) as exc:
            print(f"依赖路径分析失败：{exc}", file=sys.stderr)
            return 2

        status = result["status"]
        print("模块依赖路径分析")
        print("依赖方向：源模块 → 目标模块（源模块依赖目标模块）")
        if status == "missing_start":
            print(f"起点模块不存在：{args.start}")
        elif status == "missing_end":
            print(f"终点模块不存在：{args.end}")
        elif status == "unreachable":
            print(
                f"沿依赖方向从起点到终点不可达：{args.start} → {args.end}。"
                "不会将反向依赖视为可达路径。"
            )
        elif status == "same":
            chain = " → ".join(result["path"])
            print(f"依赖链：{chain}")
            print("边数：0")
            print("关系：起点与终点同名，是同一模块，不属于直接或间接依赖。")
        elif status == "found":
            dependency_path = result["path"]
            edge_count = len(dependency_path) - 1
            print(f"依赖链：{' → '.join(dependency_path)}")
            print(f"边数：{edge_count}")
            print(f"关系：{'直接依赖' if edge_count == 1 else '间接依赖'}")
            if result["shortest_paths"] > 1:
                print(
                    f"共有 {result['shortest_paths']} 条等长最短路径；"
                    "所示为稳定选择的一条最短链，但并非唯一。"
                )
        else:
            print(f"依赖路径分析失败：未知状态 {status!r}", file=sys.stderr)
            return 2
        return 0
    if args.command in {"dependency-diff", "compare-dependencies"}:
        try:
            for label, root in (("基线目录", args.before), ("当前目录", args.after)):
                if root.is_symlink() or not root.is_dir():
                    raise ValueError(
                        f"{label}必须是存在的普通目录（不接受符号链接）：{root}"
                    )
            result = compare_dependency_architectures(args.before, args.after)
            report = _render_dependency_diff(result)
            payload = dict(result)
            # Keep stdout machine-readable while carrying the same Chinese report
            # that is written to Markdown and making no-change status explicit.
            payload["report"] = report
            output = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
            if args.markdown_output:
                args.markdown_output.parent.mkdir(parents=True, exist_ok=True)
                args.markdown_output.write_text(report, encoding="utf-8", newline="\n")
            sys.stdout.write(output + "\n")
        except (OSError, ValueError) as exc:
            print(f"依赖差异分析失败：{exc}", file=sys.stderr)
            return 2
        return 0
    if args.command == "cycles":
        try:
            if args.workspace.is_symlink() or not args.workspace.is_dir():
                raise ValueError(
                    f"工作区必须是存在的普通目录（不接受符号链接）：{args.workspace}"
                )
            report = export_dependency_cycle_markdown(analyze_modules(args.workspace))
            sys.stdout.write(report)
            if args.markdown_output:
                args.markdown_output.parent.mkdir(parents=True, exist_ok=True)
                args.markdown_output.write_text(
                    report,
                    encoding="utf-8",
                    newline="\n",
                )
                print(f"Markdown 报告：{args.markdown_output}")
        except (OSError, ValueError) as exc:
            print(f"依赖环分析失败：{exc}", file=sys.stderr)
            return 2
        return 0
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
