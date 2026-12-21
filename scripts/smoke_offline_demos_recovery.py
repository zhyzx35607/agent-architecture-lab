"""Run all eight real offline demos and retain their diagnostic artifacts."""

import argparse
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from time import monotonic


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shared_sdk.trace import ARCHITECTURES, load_trace


# These are the deterministic outcomes of the maintained demo.py entry points.
EXPECTATIONS = {
    "01-stategraph-agent": {
        "stdout": (
            "First pass: paused; value=1; resume-at=approved",
            "Resume: completed; result=approved; steps=3",
        ),
        "events": (
            ("paused", {"node": "approved", "step": 2}),
            ("resume", {"node": "approved", "step": 2}),
            ("completed", {"step": 3}),
        ),
    },
    "02-agent-handoff-runtime": {
        "stdout": (
            "tool result: 5",
            "handoff: reviewer accepted: verify the sum",
            "publish: blocked pending approval",
            "approved publish: published:report",
        ),
        "events": (
            ("handoff", {"target": "reviewer", "outcome": "ok"}),
            ("tool_call", {"tool": "publish", "outcome": "approval_required"}),
            ("tool_call", {"tool": "publish", "outcome": "ok"}),
        ),
    },
    "03-browser-research-agent": {
        "stdout": ("Pages visited: 3", "Citations: 2; recoverable errors: 1"),
        "events": (
            ("citation", {"url": "https://news.mock.com/tech"}),
            ("citation", {"url": "https://news.mock.com/research"}),
            ("blocked", {}),
        ),
    },
    "04-safe-coding-agent": {
        "stdout": (
            "Approved patch applied within owned temporary sandbox: True",
            "AST validation: True",
            "Temporary sandbox removed.",
        ),
        "events": (
            ("approval_blocked", {}),
            ("approval_granted", {}),
            ("patch_applied", {
                "diff": "--- a/sample.py\n+++ b/sample.py\n@@ -1,2 +1,2 @@\n"
                        " def total(items):\n-    return sum(items)\n+    return sum(items, 0)\n",
            }),
        ),
    },
    "05-multi-agent-debate": {
        "stdout": ("Winner: mulch after 2 rounds", "Start with mulch and weekly hand watering"),
        "events": (("synthesis", {"winner": "mulch", "round": 2, "converged": True}),),
    },
    "06-mcts-tree-search-agent": {
        "stdout": ("Best route: garden -> orchard -> lookout",),
        "events": (
            ("tree_node", {"state": "garden", "visits": 48}),
            ("prune", {"state": "bridge", "reason": "process rejected"}),
            ("best_path", {"path": ["0", "2", "4"]}),
        ),
    },
    "07-hierarchical-memory-agent": {
        "stdout": (
            "The library opens at nine.",
            "Fact: 09:00",
            "Verified skill: ('search', 'verify', 'summarize')",
        ),
        "events": (
            ("retrieval", {"count": 1}),
            ("fact", {"actor": "semantic-graph"}),
            ("skill", {"actor": "procedural-cache"}),
        ),
    },
    "08-event-driven-swarm-bus": {
        "stdout": (
            "Worker coordinator received museum hours",
            "Task 2 completed by writer: Open daily at ten",
        ),
        "events": (
            ("publish", {"payload": {"query": "museum hours"}}),
            ("enqueue", {"parents": [1]}),
            ("claim", {"actor": "writer", "parents": [2]}),
            ("complete", {"actor": "writer", "parents": [3],
                          "payload": {"summary": "Open daily at ten"}}),
        ),
    },
}


def verify_demo(architecture, stdout_path, trace_path):
    """Check the actual output and ordered trace facts for one offline demo."""
    expected = EXPECTATIONS[architecture]
    output = stdout_path.read_text(encoding="utf-8")
    for fragment in expected["stdout"]:
        if fragment not in output:
            raise ValueError(f"Missing expected output {fragment!r}")
    trace = load_trace(trace_path)
    if trace["architecture"] != architecture:
        raise ValueError("Trace architecture does not match the executed demo")
    events = iter(trace["events"])
    for kind, facts in expected["events"]:
        if not any(
            event["kind"] == kind
            and all(event.get("data", {}).get(key) == value for key, value in facts.items())
            for event in events
        ):
            raise ValueError(f"Missing ordered trace event {kind!r} with data {facts!r}")
    return len(trace["events"])


def run_demos(output_directory, timeout):
    """Run each standalone entry point, collecting failures across all projects."""
    environment = {
        key: value for key, value in os.environ.items()
        if key.upper() not in {"OPENAI_API_KEY", "OPENAI_BASE_URL"}
    }
    environment.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    results = []
    for architecture in ARCHITECTURES:
        directory = output_directory / architecture
        stdout_path = directory / "stdout.txt"
        stderr_path = directory / "stderr.txt"
        trace_path = directory / "trace.json"
        result = {
            "architecture": architecture,
            "status": "failed",
            "returncode": None,
            "stdout": stdout_path.relative_to(output_directory).as_posix(),
            "stderr": stderr_path.relative_to(output_directory).as_posix(),
            "trace": trace_path.relative_to(output_directory).as_posix(),
            "error": None,
        }
        started = monotonic()
        try:
            directory.mkdir(parents=True, exist_ok=True)
            # A failed rerun must never pass by reusing an earlier run's trace.
            trace_path.unlink(missing_ok=True)
            with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
                process = subprocess.run(
                    [sys.executable, "-X", "utf8", "-u", str(ROOT / architecture / "demo.py"),
                     "--trace", str(trace_path)],
                    cwd=ROOT / architecture,
                    env=environment,
                    stdout=stdout,
                    stderr=stderr,
                    timeout=timeout,
                    check=False,
                )
            result["returncode"] = process.returncode
            if process.returncode:
                raise ValueError(f"Demo exited with status {process.returncode}")
            result["event_count"] = verify_demo(architecture, stdout_path, trace_path)
            result["status"] = "passed"
        except subprocess.TimeoutExpired:
            result["error"] = f"Demo timed out after {timeout:g} seconds"
        except (OSError, ValueError) as error:
            result["error"] = str(error)
        result["elapsed_seconds"] = round(monotonic() - started, 6)
        results.append(result)
        if result["status"] == "passed":
            print(f"PASS {architecture}", flush=True)
        else:
            print(f"FAIL {architecture} - {result['error']}", flush=True)

    passed = sum(result["status"] == "passed" for result in results)
    exit_code = 0 if passed == len(ARCHITECTURES) else 1
    summary = {
        "status": "passed" if passed == len(ARCHITECTURES) else "failed",
        "exit_code": exit_code,
        "python": sys.executable,
        "platform": platform.system(),
        "python_version": platform.python_version(),
        "results": results,
    }
    (output_directory / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    print(f"Offline demos passed: {passed}/{len(ARCHITECTURES)}")
    print(f"Artifacts saved to {output_directory}")
    return summary["exit_code"]


def main(argv=None):
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir", type=Path,
        help="Keep stdout, stderr, traces and summary.json here (default: a retained system temporary directory)",
    )
    parser.add_argument("--timeout", type=float, default=60, help="Seconds per demo (default: 60)")
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a finite positive number")
    try:
        output_directory = (
            args.output_dir.expanduser().resolve() if args.output_dir is not None
            else Path(tempfile.mkdtemp(prefix="offline-demos-recovery-")).resolve()
        )
        output_directory.mkdir(parents=True, exist_ok=True)
        return run_demos(output_directory, args.timeout)
    except OSError as error:
        print(f"Offline demo smoke failed - {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
