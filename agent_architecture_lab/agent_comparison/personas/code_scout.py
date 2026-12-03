"""Deterministic adapter that finds implementation seams and observable events."""

import json
import sys


def main():
    request = json.load(sys.stdin)
    if request.get("phase") == "plan":
        json.dump({"tool_calls": [
            {"name": "search_text", "arguments": {"query": "def call_tool(", "pattern": "02-agent-handoff-runtime/*.py", "limit": 1}},
            {"name": "search_text", "arguments": {"query": "def make_server(", "pattern": "replay_viewer/*.py", "limit": 1}},
            {"name": "search_text", "arguments": {"query": "def write_trace(", "pattern": "shared_sdk/*.py", "limit": 1}},
            {"name": "read_file", "arguments": {"path": "shared_sdk/trace.py"}},
        ]}, sys.stdout)
        return

    results = request.get("tool_results", [])
    runtime_hits = _result_for(results, "search_text", "def call_tool(")
    server_hits = _result_for(results, "search_text", "def make_server(")
    trace_hits = _result_for(results, "search_text", "def write_trace(")
    context = request.get("context") or "No shared context was supplied."
    task = request.get("task", "Inspect this repository.")
    report = (
        "# Implementation signals\n\n"
        f"Task: {task}\n\n"
        f"Shared context: {context}\n\n"
        "## Likely inspection seams\n\n"
        "The search results locate the handoff runtime and the replay HTTP server. These are useful seams "
        "for tracing how agents emit activity and how local users inspect that activity.\n\n"
        "## Trace contract\n\n"
        "`shared_sdk/trace.py` defines a versioned JSON envelope with sequential events, non-empty kind and "
        "label fields, and JSON-compatible data. It also checks tree-node parent references before writing.\n\n"
        "## Search evidence\n\n"
        "### Runtime definition\n\n"
        f"```text\n{_excerpt(runtime_hits)}\n```\n\n"
        "### Replay server definition\n\n"
        f"```text\n{_excerpt(server_hits)}\n```\n\n"
        "### Trace-writing definition\n\n"
        f"```text\n{_excerpt(trace_hits)}\n```\n\n"
        "The schema implementation was read through `read_file shared_sdk/trace.py`.\n"
    )
    json.dump({"answer": report, "artifacts": [{"name": "implementation-signals.md", "content": report}]}, sys.stdout)


def _result_for(results, tool, query_or_path):
    for item in results:
        if item.get("name", item.get("tool")) != tool:
            continue
        arguments = item.get("arguments", {})
        if arguments.get("query", arguments.get("path")) == query_or_path:
            return item.get("result", item.get("output", ""))
    return ""


def _excerpt(value, limit=600):
    if isinstance(value, dict):
        value = value.get("content", value.get("text", json.dumps(value, ensure_ascii=False, indent=2)))
    elif isinstance(value, list):
        value = "\n".join(str(item) for item in value)
    value = str(value).strip()
    return value[:limit] + ("…" if len(value) > limit else "")


if __name__ == "__main__":
    main()
