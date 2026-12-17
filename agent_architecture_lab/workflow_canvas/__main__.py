"""Inspect and export Workflow Canvas workflows."""

import argparse
import sys
from pathlib import Path

import yaml

from .engine import load_workflow
from .graph import export_mermaid


def _error_message(error):
    message = str(error)
    if message == "Workflow needs at least one node":
        return "空流程无法生成流程图，请至少添加一个节点。"
    if message.startswith("Edge references missing source node: "):
        return f"连线引用了不存在的起始节点：{message.removeprefix('Edge references missing source node: ')}"
    if message.startswith("Edge references missing target node: "):
        return f"连线引用了不存在的目标节点：{message.removeprefix('Edge references missing target node: ')}"
    if message.startswith("Node ") and message.endswith(" has an unsupported type"):
        node_id = message.removeprefix("Node ").removesuffix(" has an unsupported type")
        return f"节点 {node_id} 的类型不受支持，无法生成流程图。"
    return f"无法生成流程图：{message}"


def main(argv=None):
    parser = argparse.ArgumentParser(description="导出 Workflow Canvas 工作流图")
    subparsers = parser.add_subparsers(dest="command", required=True)
    graph = subparsers.add_parser("graph", help="将工作流导出为 Mermaid 图")
    graph.add_argument("source", type=Path, help="工作流 YAML 文件")
    graph.add_argument("--mermaid-output", type=Path, help="Mermaid 输出文件（默认输出到 stdout）")
    args = parser.parse_args(argv)

    if args.command == "graph":
        try:
            workflow = load_workflow(args.source)
            mermaid = export_mermaid(workflow)
            if args.mermaid_output:
                args.mermaid_output.parent.mkdir(parents=True, exist_ok=True)
                args.mermaid_output.write_text(mermaid, encoding="utf-8", newline="\n")
            else:
                sys.stdout.write(mermaid)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            print(_error_message(exc), file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
