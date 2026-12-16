#!/usr/bin/env python3
"""Run the local architecture comparison and verify its replay comparison entry."""

from __future__ import annotations

from http.client import HTTPConnection
import hashlib
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
from urllib.parse import quote


ROOT = Path(__file__).resolve().parents[1]
COMPARATOR = ROOT / "scripts" / "compare_architectures.py"
ARCHITECTURES = ("01-stategraph-agent", "02-agent-handoff-runtime")
METRIC_KEYS = (
    "completion_status",
    "output_correctness",
    "tool_calls",
    "execution_steps",
    "event_count",
    "elapsed_ms",
    "model_calls",
)


def _request(port: int, path: str) -> tuple[int, bytes]:
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _start_viewer(directory: Path) -> tuple[subprocess.Popen[str], int]:
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "replay_viewer",
            "--traces",
            str(directory),
            "--port",
            "0",
        ],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    assert process.stdout is not None
    lines: Queue[str | None] = Queue()

    def collect_output() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    Thread(target=collect_output, daemon=True).start()
    deadline = monotonic() + 10
    output: list[str] = []
    try:
        while monotonic() < deadline:
            try:
                line = lines.get(timeout=min(0.1, deadline - monotonic()))
            except Empty:
                if process.poll() is not None:
                    raise RuntimeError("Replay viewer exited before announcing its address: " + "".join(output))
                continue
            if line is None:
                break
            output.append(line)
            match = re.search(r"Replay viewer at http://127\.0\.0\.1:(\d+)/", line)
            if match:
                return process, int(match.group(1))
        raise RuntimeError("Replay viewer did not announce its address: " + "".join(output))
    except Exception:
        _stop_viewer(process)
        raise


def _stop_viewer(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _json_request(port: int, path: str) -> object:
    status, body = _request(port, path)
    if status != 200:
        raise RuntimeError(f"GET {path} returned HTTP {status}: {body.decode('utf-8', errors='replace')}")
    try:
        return json.loads(body)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"GET {path} did not return valid JSON") from error


def _snapshot(directory: Path) -> dict[str, str]:
    return {
        path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def _trace_names(listing: object) -> list[str]:
    if isinstance(listing, dict):
        listing = listing.get("traces")
    if not isinstance(listing, list):
        raise RuntimeError("Trace listing is not an array")
    names = []
    for entry in listing:
        if isinstance(entry, str):
            names.append(entry)
        elif isinstance(entry, dict) and isinstance(entry.get("name"), str):
            names.append(entry["name"])
        else:
            raise RuntimeError("Trace listing contains an entry without a trace name")
    return names


def _strings(value: object) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return {item for nested in value.values() for item in _strings(nested)}
    if isinstance(value, list):
        return {item for nested in value for item in _strings(nested)}
    return set()


def _verify_trace(architecture: str, trace: object, stats: object) -> int:
    if not isinstance(trace, dict) or not isinstance(stats, dict):
        raise RuntimeError(f"Trace and stats for {architecture} must be JSON objects")
    if trace.get("version") != 1 or trace.get("architecture") != architecture:
        raise RuntimeError(f"Trace envelope does not identify {architecture}")
    events = trace.get("events")
    if not isinstance(events, list) or not events:
        raise RuntimeError(f"Trace for {architecture} has no events")
    if [event.get("sequence") for event in events if isinstance(event, dict)] != list(range(1, len(events) + 1)):
        raise RuntimeError(f"Trace for {architecture} does not have its own ordered sequence")

    terminal = events[-1]
    if not isinstance(terminal, dict) or not isinstance(terminal.get("data"), dict):
        raise RuntimeError(f"Trace for {architecture} has no terminal record data")
    data = terminal["data"]
    metrics = data.get("metrics")
    if not isinstance(metrics, dict):
        raise RuntimeError(f"Terminal record for {architecture} omitted recorded metrics")
    for key in METRIC_KEYS:
        if key not in stats or metrics.get(key) != stats[key]:
            raise RuntimeError(f"Trace metric {key} for {architecture} did not match stats.json")

    final_output = data.get("final_output", data.get("output"))
    output_files = stats.get("output_files")
    if final_output is None or not isinstance(output_files, list):
        raise RuntimeError(f"Terminal record for {architecture} omitted its final output")
    output_paths = {entry.get("path") for entry in output_files if isinstance(entry, dict)}
    if not output_paths or not output_paths.issubset(_strings(final_output)):
        raise RuntimeError(f"Final output record for {architecture} did not contain the recorded output paths")
    return len(events)


def _create_inputs(directory: Path) -> dict[str, bytes]:
    files = {
        "batch/records.csv": b"kind,value\nfixture,17\n",
        "batch/summary.md": "# Synthetic smoke fixture\nlocal replay verification\n".encode("utf-8"),
        "notes/readme.txt": b"Synthetic input for the local run comparison smoke check.\n",
        "opaque/sample.bin": b"fixture\x00payload\xff",
    }
    for relative_path, contents in files.items():
        path = directory / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
    return files


def _run_comparator(input_directory: Path, output_directory: Path, scratch: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(COMPARATOR),
            "--task",
            "local-file-sort",
            "--architectures",
            *ARCHITECTURES,
            "--input-dir",
            str(input_directory),
            "--output-dir",
            str(output_directory),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONUTF8": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=45,
    )
    if result.returncode != 0:
        details = (result.stdout + result.stderr).replace(str(scratch), "<TMPDIR>")
        raise RuntimeError("Architecture comparator failed:\n" + details)


def _verify_results(output_directory: Path, source_files: dict[str, bytes]) -> dict[str, dict[str, object]]:
    comparison = json.loads((output_directory / "comparison.json").read_text(encoding="utf-8"))
    if comparison.get("architectures") != list(ARCHITECTURES):
        raise RuntimeError("comparison.json did not record the two expected architectures")
    if comparison.get("input_digests_equal") is not True or comparison.get("winner") is not None:
        raise RuntimeError("comparison.json did not preserve equal inputs and neutral winner status")

    expected_outputs = {
        "table/batch/records.csv": source_files["batch/records.csv"],
        "markdown/batch/summary.md": source_files["batch/summary.md"],
        "text/notes/readme.txt": source_files["notes/readme.txt"],
        "other/opaque/sample.bin": source_files["opaque/sample.bin"],
    }
    records = {}
    for architecture in ARCHITECTURES:
        run_directory = output_directory / architecture
        stats = json.loads((run_directory / "stats.json").read_text(encoding="utf-8"))
        trace_path = run_directory / "trace.json"
        trace = json.loads(trace_path.read_text(encoding="utf-8"))
        if comparison.get("results", {}).get(architecture) != stats:
            raise RuntimeError(f"comparison.json did not preserve the recorded stats for {architecture}")
        if stats.get("architecture") != architecture:
            raise RuntimeError(f"stats.json did not identify {architecture}")
        if stats.get("completion_status") != "已完成" or stats.get("output_correctness") != "正确":
            raise RuntimeError(f"The real local task did not complete correctly for {architecture}")
        if not isinstance(stats.get("elapsed_ms"), (int, float)) or stats["elapsed_ms"] <= 0:
            raise RuntimeError(f"Measured elapsed time is missing for {architecture}")
        if {entry.get("path") for entry in stats.get("output_files", [])} != set(expected_outputs):
            raise RuntimeError(f"Recorded output manifest is incomplete for {architecture}")
        for relative_path, expected_contents in expected_outputs.items():
            actual_contents = (run_directory / "output" / relative_path).read_bytes()
            if actual_contents != expected_contents:
                raise RuntimeError(f"Actual output differed from its input for {architecture}: {relative_path}")
        event_count = _verify_trace(architecture, trace, stats)
        records[architecture] = {"stats": stats, "trace": trace, "event_count": event_count}
    return records


def _verify_viewer(output_directory: Path, records: dict[str, dict[str, object]]) -> dict[str, object]:
    process, port = _start_viewer(output_directory)
    try:
        before_requests = _snapshot(output_directory)
        status, page = _request(port, "/replay/compare")
        if status != 200:
            raise RuntimeError(f"GET /replay/compare returned HTTP {status}")
        page_text = page.decode("utf-8", errors="replace")
        range_controls = re.findall(r"<input\b[^>]*\btype=[\"']range[\"'][^>]*>", page_text, re.IGNORECASE)
        control_ids = [
            match.group(1)
            for control in range_controls
            if (match := re.search(r"\bid=[\"']([^\"']+)[\"']", control, re.IGNORECASE))
        ]
        comparison_control_ids = {"stategraph-step", "handoff-step"}
        if (len(control_ids) != len(range_controls)
                or len(set(control_ids)) != len(control_ids)
                or not comparison_control_ids.issubset(control_ids)):
            raise RuntimeError("Comparison page did not expose independent step controls for both traces")
        if any(architecture not in page_text for architecture in ARCHITECTURES):
            raise RuntimeError("Comparison page did not identify both architecture lanes")

        runs = _json_request(port, "/api/comparison/runs")
        if not isinstance(runs, list):
            raise RuntimeError("Comparison run listing is not an array")
        listed_runs = {}
        for run in runs:
            if not isinstance(run, dict) or run.get("architecture") not in ARCHITECTURES:
                raise RuntimeError("Comparison run listing contains an invalid architecture entry")
            architecture = run["architecture"]
            if architecture in listed_runs:
                raise RuntimeError(f"Comparison run listing contains a duplicate for {architecture}")
            if run.get("trace") != f"{architecture}/trace.json":
                raise RuntimeError(f"Comparison run listing has an unexpected trace path for {architecture}")
            if run.get("stats") != records[architecture]["stats"]:
                raise RuntimeError(f"Comparison run listing changed the recorded stats for {architecture}")
            listed_runs[architecture] = run
        if set(listed_runs) != set(ARCHITECTURES):
            raise RuntimeError("Comparison run listing did not expose both recorded architectures")

        names = _trace_names(_json_request(port, "/api/traces"))
        if set(names) != {f"{architecture}/trace.json" for architecture in ARCHITECTURES}:
            raise RuntimeError("Trace listing did not expose the two nested architecture traces")
        loaded: dict[str, object] = {}
        for name in names:
            trace = _json_request(port, "/api/traces/" + quote(name, safe="/"))
            if isinstance(trace, dict) and trace.get("architecture") in ARCHITECTURES:
                architecture = trace["architecture"]
                if architecture in loaded:
                    raise RuntimeError(f"Viewer listed more than one trace for {architecture}")
                loaded[architecture] = trace
        if set(loaded) != set(ARCHITECTURES):
            raise RuntimeError("Viewer trace API did not expose both architecture traces")
        for architecture in ARCHITECTURES:
            if loaded[architecture] != records[architecture]["trace"]:
                raise RuntimeError(f"Viewer response changed the recorded trace for {architecture}")
            _verify_trace(architecture, loaded[architecture], records[architecture]["stats"])
        after_requests = _snapshot(output_directory)
        if after_requests != before_requests:
            raise RuntimeError("Viewer requests changed files in the comparison result directory")
        return {
            "page": "/replay/compare",
            "trace_names": names,
            "comparison_runs": len(listed_runs),
            "independent_step_controls": len(comparison_control_ids),
        }
    finally:
        _stop_viewer(process)


def main() -> int:
    with TemporaryDirectory(prefix="local-run-comparison-smoke-") as temporary:
        scratch = Path(temporary)
        input_directory = scratch / "input"
        output_directory = scratch / "results"
        input_directory.mkdir()
        source_files = _create_inputs(input_directory)
        _run_comparator(input_directory, output_directory, scratch)
        records = _verify_results(output_directory, source_files)
        viewer = _verify_viewer(output_directory, records)
        evidence = {
            "result": "passed",
            "task": "local-file-sort",
            "architectures": {
                architecture: {
                    "trace_events": records[architecture]["event_count"],
                    "completion_status": records[architecture]["stats"]["completion_status"],
                    "output_correctness": records[architecture]["stats"]["output_correctness"],
                    "elapsed_ms": records[architecture]["stats"]["elapsed_ms"],
                    "output_files": len(records[architecture]["stats"]["output_files"]),
                }
                for architecture in ARCHITECTURES
            },
            "viewer": viewer,
            "result_files_unchanged_after_viewer_requests": True,
        }
        print(json.dumps(evidence, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        print(f"Smoke failed: {error}", file=sys.stderr)
        raise SystemExit(1)
