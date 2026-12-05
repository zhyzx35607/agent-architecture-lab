"""Run every offline suite and demo, calibrate the replay schema, and update the matrix."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from benchmarks.compare_all import write_matrix
from shared_sdk.trace import ARCHITECTURES, load_trace

ROOT = Path(__file__).resolve().parent
PROJECTS = ARCHITECTURES
MIN_TESTS = 200


def run(directory, env, arguments):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", *arguments], cwd=directory, env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    print(result.stdout, end="", flush=True)
    print(result.stderr, end="", file=sys.stderr, flush=True)
    return result


def _failure_summary(result, label):
    output = "\n".join(part for part in (result.stdout, result.stderr) if part.strip())
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    failures = [line for line in lines if line.startswith(("FAIL:", "ERROR:"))]
    causes = [line for line in lines if re.search(
        r"(?:AssertionError|PermissionError|FileNotFoundError|OSError|Rejected):", line,
    )]
    detail = "; ".join((failures[-5:] + causes[-5:]) or lines[-4:])
    detail = re.sub(
        r"(?i)\b(password|secret|token|api[_-]?key)\s*[:=]\s*[^\s,;]+",
        r"\1=[REDACTED]", detail,
    )
    detail = re.sub(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16})\b",
                    "[REDACTED]", detail)
    return f"{label} exited {result.returncode}" + (f": {detail[-1200:]}" if detail else "")


def _annotation_message(message):
    return (message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            .replace(":", "%3A").replace(",", "%2C"))


def verify(scratch, report, export, env):
    traces = scratch / "traces"
    traces.mkdir()
    env.update({"PYTHONUTF8": "1", "TEMP": str(scratch), "TMP": str(scratch),
                "TMPDIR": str(scratch), "LAB_TEST_TRACES": str(traces)})
    results = {}
    failures = []
    for name in PROJECTS:
        print(f"\n{name}", flush=True)
        project = ROOT / name
        requirements = project / "requirements.txt"
        if not (project / "README.md").is_file() or not requirements.is_file():
            failures.append(f"{name} README or requirements file is missing")
            continue
        if any(line.strip() and not line.lstrip().startswith("#")
               for line in requirements.read_text(encoding="utf-8").splitlines()):
            failures.append(f"{name} declares pip dependencies")
            continue
        metrics = scratch / f"{name}.metrics.json"
        trace_file = traces / f"{name}.json"
        try:
            project_env = {key: value for key, value in env.items() if key != "LAB_TEST_TRACES"}
            tests = run(project, project_env, [str(ROOT / "benchmarks" / "test_metrics.py"), str(metrics)])
            if tests.returncode:
                raise ValueError(_failure_summary(tests, "Prototype unit tests"))
            demo = run(project, env, ["demo.py", "--trace", str(trace_file)])
            if demo.returncode:
                raise ValueError(_failure_summary(demo, "Offline demo"))
            if not demo.stdout.strip():
                raise ValueError("Offline demo produced no output")
            trace = load_trace(trace_file)
            if trace["architecture"] != name:
                raise ValueError("Trace architecture does not match its project")
            row = json.loads(metrics.read_text(encoding="utf-8"))
            if not row["executable_lines"]:
                raise ValueError("Missing prototype coverage metrics")
            results[name] = {**row, "steps": len(trace["events"])}
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            failures.append(f"{name} · {exc}")
    print("\nShared SDK and replay tests", flush=True)
    shared_tests = 0
    try:
        shared = run(ROOT, env, ["-m", "unittest", "discover", "-s", "tests", "-v"])
        match = re.search(r"Ran (\d+) tests? in", shared.stderr)
        shared_tests = int(match[1]) if match else 0
        if shared.returncode or not shared_tests or "skipped=" in shared.stderr:
            failures.append(_failure_summary(shared, "Shared SDK or replay tests"))
        print("\nTool-contract analyzer tests", flush=True)
        analyzer = run(ROOT, env, ["-m", "unittest", "discover", "-s",
                                   "agent_architecture_lab/tests", "-v"])
        match = re.search(r"Ran (\d+) tests? in", analyzer.stderr)
        analyzer_tests = int(match[1]) if match else 0
        shared_tests += analyzer_tests
        if analyzer.returncode or not analyzer_tests or "skipped=" in analyzer.stderr:
            failures.append(_failure_summary(analyzer, "Tool-contract analyzer tests"))
    except subprocess.TimeoutExpired:
        failures.append("Shared SDK or replay tests timed out")
    print("\nWorkflow canvas serialization and graph tests", flush=True)
    try:
        canvas_tests = run(
            ROOT, env,
            ["-m", "unittest", "discover", "-s", "agent_architecture_lab/workflow_canvas/tests", "-v"],
        )
        match = re.search(r"Ran (\d+) tests? in", canvas_tests.stderr)
        canvas_count = int(match[1]) if match else 0
        shared_tests += canvas_count
        if canvas_tests.returncode or not canvas_count or "skipped=" in canvas_tests.stderr:
            failures.append(_failure_summary(canvas_tests, "Workflow canvas tests"))
    except subprocess.TimeoutExpired:
        failures.append("Workflow canvas tests timed out")
    print("\nTool-plan compiler tests", flush=True)
    tool_plan_tests = 0
    try:
        tool_plan = run(ROOT, env, ["-m", "unittest", "discover", "-s", "tool_plan/tests", "-v"])
        match = re.search(r"Ran (\d+) tests? in", tool_plan.stderr)
        tool_plan_tests = int(match[1]) if match else 0
        if tool_plan.returncode or not tool_plan_tests or "skipped=" in tool_plan.stderr:
            failures.append(_failure_summary(tool_plan, "Tool-plan compiler tests"))
    except subprocess.TimeoutExpired:
        failures.append("Tool-plan compiler tests timed out")
    count = shared_tests + tool_plan_tests + sum(result["tests"] for result in results.values())
    print(f"\n{count} tests across {len(results)} verified prototypes and shared components", flush=True)
    for failure in failures:
        print(failure, file=sys.stderr)
        print(f"::error title=Prototype verification failure::{_annotation_message(failure)}")
    if count < MIN_TESTS:
        print(f"Expected at least {MIN_TESTS} passing tests", file=sys.stderr)
    if failures or len(results) != len(PROJECTS) or count < MIN_TESTS:
        return 1
    write_matrix(report, results)
    if export:
        export.mkdir(parents=True, exist_ok=True)
        for trace_file in traces.glob("*.json"):
            shutil.copyfile(trace_file, export / trace_file.name)
    print(f"Architecture matrix saved to {report.name}", flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traces", type=Path, help="Keep the verified demo JSON files in this directory")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="architecture-verify-") as directory:
        return verify(Path(directory), ROOT / "docs" / "architecture-matrix.md", args.traces, os.environ.copy())


if __name__ == "__main__":
    raise SystemExit(main())
