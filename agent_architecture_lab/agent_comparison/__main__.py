"""Run and export a local agent comparison."""

import argparse
import json
from pathlib import Path
import sys

from .core import export_mermaid, load_personas, run_comparison, write_report


class _ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        if prefix is None:
            prefix = "用法："
        elif prefix == "usage: ":
            prefix = "用法："
        return super()._format_usage(usage, actions, groups, prefix)


class _ChineseArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", _ChineseHelpFormatter)
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)
        self._positionals.title = "命令"
        self._optionals.title = "选项"
        self.add_argument("-h", "--help", action="help", help="显示帮助信息并退出")


def main(argv=None):
    parser = _ChineseArgumentParser(description="运行本地 Agent 比较并导出项目模块依赖图")
    subparsers = parser.add_subparsers(
        dest="command", required=True, title="命令", parser_class=_ChineseArgumentParser
    )
    subparsers.add_parser("personas", help="列出已配置的人设")
    run = subparsers.add_parser(
        "run", help="在本地项目上运行所选人设并导出模块依赖图"
    )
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
    args = parser.parse_args(argv)
    if args.command == "personas":
        print(json.dumps([{key: persona[key] for key in ("name", "description")}
                          for persona in load_personas()], ensure_ascii=False, indent=2))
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
