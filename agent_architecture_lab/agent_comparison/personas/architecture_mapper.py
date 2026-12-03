"""Deterministic adapter that maps the repository from its public entry points."""

import json
import sys


def main():
    request = json.load(sys.stdin)
    if request.get("phase") == "plan":
        json.dump({"tool_calls": [
            {"name": "list_files", "arguments": {"pattern": "*.py", "limit": 40}},
            {"name": "read_file", "arguments": {"path": "README.md"}},
            {"name": "read_file", "arguments": {"path": "run_checks.py"}},
        ]}, sys.stdout)
        return

    results = request.get("tool_results", [])
    readme = _result_for(results, "read_file", "README.md")
    checks = _result_for(results, "read_file", "run_checks.py")
    context = request.get("context") or "No shared context was supplied."
    task = request.get("task", "Inspect this repository.")
    report = (
        "# Repository map\n\n"
        f"Task: {task}\n\n"
        f"Shared context: {context}\n\n"
        "## Entry points and organization\n\n"
        "The repository README documents eight standalone architecture experiments and identifies "
        "the local verification and replay entry points.\n\n"
        "## Verification flow\n\n"
        "`run_checks.py` discovers each architecture project, runs its unit tests and offline demo, "
        "validates trace output, then runs shared SDK and replay checks. This makes it the repository-wide "
        "verification entry point.\n\n"
        "## Evidence collected\n\n"
        "The README and verification runner were read directly through the configured repository tools. "
        "The README describes the eight experiments and documents `python run_checks.py`. The runner "
        "executes each experiment's tests and offline demo, validates its trace, then runs shared tests.\n\n"
        "### Verification runner evidence\n\n"
        f"```python\n{_excerpt(checks, 800)}\n```\n"
    )
    json.dump({"answer": report, "artifacts": [{"name": "repository-map.md", "content": report}]}, sys.stdout)


def _result_for(results, tool, path=None):
    for item in results:
        if item.get("name", item.get("tool")) != tool:
            continue
        arguments = item.get("arguments", {})
        if path is not None and arguments.get("path") != path:
            continue
        return item.get("result", item.get("output", ""))
    return ""


def _excerpt(value, limit=800):
    if isinstance(value, dict):
        value = value.get("content", value.get("text", json.dumps(value, ensure_ascii=False, indent=2)))
    elif isinstance(value, list):
        value = "\n".join(str(item) for item in value)
    value = str(value).strip()
    return value[:limit] + ("…" if len(value) > limit else "")


if __name__ == "__main__":
    main()
