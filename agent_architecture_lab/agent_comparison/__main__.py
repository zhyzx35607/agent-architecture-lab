"""Run and export a local agent comparison."""

import argparse
import json
from pathlib import Path
import sys

from .core import load_personas, run_comparison, write_report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("personas", help="list configured personas")
    run = subparsers.add_parser("run", help="run selected personas on a shared task")
    run.add_argument("--task", required=True)
    run.add_argument("--personas", nargs="+", required=True)
    run.add_argument("--context")
    run.add_argument("--context-file", type=Path)
    run.add_argument("--workspace", type=Path, default=Path.cwd())
    run.add_argument("--timeout", type=float, default=30)
    run.add_argument("--max-tool-calls", type=int, default=10)
    run.add_argument("--output-dir", type=Path, default=Path("comparison-runs"))
    run.add_argument("--json", action="store_true", help="print the full JSON report")
    args = parser.parse_args(argv)
    if args.command == "personas":
        print(json.dumps([{key: persona[key] for key in ("name", "description")}
                          for persona in load_personas()], ensure_ascii=False, indent=2))
        return 0
    if args.context is not None and args.context_file is not None:
        parser.error("choose --context or --context-file")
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
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"comparison failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Comparison {report['id']} · {len(report['agents'])} personas")
        for agent in report["agents"]:
            print(f"\n{agent['name']} · {agent['status']} · {agent['elapsed_seconds']:.3f}s")
            print(agent["answer"] or agent.get("error", "No answer"))
            tool_events = [event for event in agent["events"] if event["kind"] == "tool_call"]
            print("Tool activity:")
            if tool_events:
                for event in tool_events:
                    data = event["data"]
                    print(f"  {data.get('name', 'tool')} · {event['label']}")
                    print("  " + json.dumps(
                        {key: data[key] for key in ("arguments", "result") if key in data},
                        ensure_ascii=False,
                    ))
            else:
                print("  No tool calls.")
            print("Produced files:")
            if agent["artifacts"]:
                for artifact in agent["artifacts"]:
                    print(f"  {artifact['path']}")
            else:
                print("  No files produced.")
        print(f"\nJSON report: {json_path}")
        print(f"Markdown report: {markdown_path}")
    return 0 if all(agent["status"] == "complete" for agent in report["agents"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
