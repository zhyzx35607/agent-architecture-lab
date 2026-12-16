#!/usr/bin/env python3
"""Run the local architecture comparison and verify its replay comparison entry."""

from __future__ import annotations

import argparse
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

from playwright.sync_api import Error as PlaywrightError, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
COMPARATOR = ROOT / "scripts" / "compare_architectures.py"
ARCHITECTURES = ("01-stategraph-agent", "02-agent-handoff-runtime")
DEFAULT_EVIDENCE_DIRECTORY = ROOT / "docs" / "evidence" / "local-run-comparison"
METRIC_KEYS = (
    "completion_status",
    "output_correctness",
    "tool_calls",
    "execution_steps",
    "event_count",
    "elapsed_ms",
    "model_calls",
    "model_usage",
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
            match = re.search(
                r"比较与回放服务已启动 http://127\.0\.0\.1:(\d+)/",
                line,
            )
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


def _snapshot_digest(snapshot: dict[str, str]) -> str:
    serialized = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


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
    if terminal["data"].get("model_outputs") != stats.get("model_outputs"):
        raise RuntimeError(f"Trace model outputs for {architecture} did not match stats.json")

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
    expected_prompt = (
        "按扩展名将这些本地文件归入 markdown、table、text 或 other 分类，"
        "并检查整理结果。输入文件相对路径如下：\n"
        + "\n".join(f"- {path}" for path in sorted(source_files))
    )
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
        model_outputs = stats.get("model_outputs")
        expected_method = "generate" if architecture == ARCHITECTURES[0] else "respond"
        if (stats.get("model_calls") != 1 or not isinstance(model_outputs, list)
                or len(model_outputs) != 1):
            raise RuntimeError(f"The default local model was not called exactly once for {architecture}")
        model_call = model_outputs[0]
        if not isinstance(model_call, dict) or model_call.get("method") != expected_method:
            raise RuntimeError(f"The architecture model method was not recorded for {architecture}")
        if model_call.get("prompt") != expected_prompt:
            raise RuntimeError(f"The common task prompt was not recorded for {architecture}")
        expected_model_output = (
            "offline-stub: model calls are disabled"
            if architecture == ARCHITECTURES[0]
            else f"offline: {expected_prompt.strip()}"
        )
        if model_call.get("output") != expected_model_output:
            raise RuntimeError(f"The default local model output was not recorded for {architecture}")
        if expected_model_output not in stats.get("model_usage", ""):
            raise RuntimeError(f"The model usage summary omitted the output for {architecture}")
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


def _verify_browser(
    port: int,
    output_directory: Path,
    records: dict[str, dict[str, object]],
) -> dict[str, object]:
    browser_errors = {
        "console_error_count": 0,
        "page_error_count": 0,
        "http_5xx_count": 0,
    }
    before_interaction = _snapshot(output_directory)

    def inspect_console(message: object) -> None:
        if getattr(message, "type", None) == "error":
            browser_errors["console_error_count"] += 1

    def inspect_response(response: object) -> None:
        if getattr(response, "status", 0) >= 500:
            browser_errors["http_5xx_count"] += 1

    lanes: dict[str, dict[str, object]] = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.on("console", inspect_console)
            page.on("pageerror", lambda error: browser_errors.__setitem__(
                "page_error_count", browser_errors["page_error_count"] + 1
            ))
            page.on("response", inspect_response)
            page.goto(f"http://127.0.0.1:{port}/replay/compare", wait_until="networkidle", timeout=15000)
            page.wait_for_function(
                "() => ['stategraph', 'handoff'].every(key => {"
                "const step = document.getElementById(key + '-step');"
                "return step && !step.disabled && document.getElementById(key + '-count').textContent;"
                "})",
                timeout=10000,
            )
            if page.locator("#comparison-title").inner_text() != "架构运行轨迹比较":
                raise RuntimeError("Browser did not load the architecture comparison page")

            for key, architecture in zip(("stategraph", "handoff"), ARCHITECTURES):
                expected_trace = f"{architecture}/trace.json"
                lane = records[architecture]
                event_count = lane["event_count"]
                if event_count < 2:
                    raise RuntimeError(f"Browser smoke requires multiple trace events for {architecture}")
                selector = page.locator(f"#{key}-run")
                step = page.locator(f"#{key}-step")
                if selector.input_value() != expected_trace:
                    raise RuntimeError(f"Browser did not select the recorded run for {architecture}")
                if selector.locator("option").count() != 1:
                    raise RuntimeError(f"Browser run selector did not expose the expected run for {architecture}")
                if step.get_attribute("max") != str(event_count) or step.input_value() != "1":
                    raise RuntimeError(f"Browser step control did not initialize the trace for {architecture}")
                if page.locator(f"#{key}-event-title").inner_text() != lane["trace"]["events"][0]["label"]:
                    raise RuntimeError(f"Browser did not render the first trace event for {architecture}")

                metric_labels = page.locator(f"#{key}-metrics dt").all_text_contents()
                if "模型调用" not in metric_labels:
                    raise RuntimeError(f"Browser omitted the model-call metric for {architecture}")
                trace = lane["trace"]
                final_data = trace["events"][-1]["data"]
                final_output = final_data.get("final_output", final_data.get("output"))
                rendered_output = page.locator(f"#{key}-output").inner_text()
                expected_output = (
                    final_output if isinstance(final_output, str)
                    else json.dumps(final_output, ensure_ascii=False, indent=2)
                )
                if rendered_output != expected_output:
                    raise RuntimeError(f"Browser did not render the recorded final output for {architecture}")
                lanes[architecture] = {
                    "selected_trace": expected_trace,
                    "trace_events": event_count,
                    "recorded_metrics": len(metric_labels),
                    "final_output_rendered": True,
                }

            stategraph_step = page.locator("#stategraph-step")
            handoff_step = page.locator("#handoff-step")
            stategraph_step.focus()
            stategraph_step.press("ArrowRight")
            page.wait_for_function("() => document.getElementById('stategraph-count').textContent.startsWith('2 /')")
            if page.locator("#handoff-count").inner_text() != "1 / " + str(records[ARCHITECTURES[1]]["event_count"]):
                raise RuntimeError("Changing the stategraph step also changed the handoff step")
            handoff_step.focus()
            handoff_step.press("ArrowRight")
            page.wait_for_function("() => document.getElementById('handoff-count').textContent.startsWith('2 /')")
            if page.locator("#stategraph-count").inner_text() != "2 / " + str(records[ARCHITECTURES[0]]["event_count"]):
                raise RuntimeError("Changing the handoff step also changed the stategraph step")
            for key, architecture in zip(("stategraph", "handoff"), ARCHITECTURES):
                page.locator(f"#{key}-step").evaluate(
                    "element => { element.value = '1'; element.dispatchEvent(new Event('input', { bubbles: true })); }"
                )
                play = page.locator(f"#{key}-play")
                play.click()
                page.wait_for_function(
                    f"() => document.getElementById('{key}-count').textContent.startsWith('2 /')",
                    timeout=3000,
                )
                play.click()
                paused_count = page.locator(f"#{key}-count").inner_text()
                page.wait_for_timeout(750)
                if page.locator(f"#{key}-count").inner_text() != paused_count:
                    raise RuntimeError(f"Playback did not pause for {architecture}")
                lanes[architecture]["step_control_advanced"] = True
                lanes[architecture]["playback_advanced_and_paused"] = True
        finally:
            browser.close()

    after_interaction = _snapshot(output_directory)
    if after_interaction != before_interaction:
        raise RuntimeError("Browser interactions changed files in the comparison result directory")
    if any(browser_errors.values()):
        raise RuntimeError("Browser acceptance detected a console error, page error, or HTTP 5xx response")
    return {
        "result": "passed",
        "trace_source": "freshly_generated_by_compare_architectures.py",
        "browser": "chromium",
        "page": "/replay/compare",
        "lanes": lanes,
        "browser_errors": browser_errors,
        "result_tree_sha256_before_interaction": _snapshot_digest(before_interaction),
        "result_tree_sha256_after_interaction": _snapshot_digest(after_interaction),
        "result_files_unchanged_during_browser_interaction": True,
    }


def _verify_viewer(
    output_directory: Path,
    records: dict[str, dict[str, object]],
) -> dict[str, object]:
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
        browser = _verify_browser(port, output_directory, records)
        return {
            "page": "/replay/compare",
            "trace_names": names,
            "comparison_runs": len(listed_runs),
            "independent_step_controls": len(comparison_control_ids),
            "browser_acceptance": browser,
        }
    finally:
        _stop_viewer(process)


class ChineseArgumentParser(argparse.ArgumentParser):
    def format_help(self) -> str:
        return (
            super().format_help()
            .replace("usage:", "用法：", 1)
            .replace("options:", "选项：", 1)
            .replace("show this help message and exit", "显示此帮助信息并退出")
        )


def _parse_args() -> argparse.Namespace:
    parser = ChineseArgumentParser(description="运行本地架构比较并通过浏览器验收轨迹比较页")
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        default=DEFAULT_EVIDENCE_DIRECTORY,
        help="脱敏验收 JSON 的输出目录（默认：docs/evidence/local-run-comparison）",
    )
    return parser.parse_args()


def _write_evidence(directory: Path, smoke: dict[str, object], browser: dict[str, object]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "smoke.json").write_text(
        json.dumps(smoke, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (directory / "browser-acceptance.json").write_text(
        json.dumps(browser, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    args = _parse_args()
    with TemporaryDirectory(prefix="local-run-comparison-smoke-") as temporary:
        scratch = Path(temporary)
        input_directory = scratch / "input"
        output_directory = scratch / "results"
        input_directory.mkdir()
        source_files = _create_inputs(input_directory)
        _run_comparator(input_directory, output_directory, scratch)
        records = _verify_results(output_directory, source_files)
        viewer = _verify_viewer(output_directory, records)
        browser = viewer["browser_acceptance"]
        smoke_evidence = {
            "result": "passed",
            "task": "local-file-sort",
            "architectures": {
                architecture: {
                    "trace_events": records[architecture]["event_count"],
                    "completion_status": records[architecture]["stats"]["completion_status"],
                    "output_correctness": records[architecture]["stats"]["output_correctness"],
                    "elapsed_ms": records[architecture]["stats"]["elapsed_ms"],
                    "model_calls": records[architecture]["stats"]["model_calls"],
                    "output_files": len(records[architecture]["stats"]["output_files"]),
                }
                for architecture in ARCHITECTURES
            },
            "viewer": {
                "page": viewer["page"],
                "comparison_runs": viewer["comparison_runs"],
                "independent_step_controls": viewer["independent_step_controls"],
            },
            "result_files_unchanged_after_viewer_requests": True,
            "result_files_unchanged_during_browser_interaction": True,
            "browser_acceptance_file": "browser-acceptance.json",
        }
        _write_evidence(args.evidence_dir, smoke_evidence, browser)
        print(json.dumps(smoke_evidence, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, PlaywrightError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        print(f"Smoke failed: {error}", file=sys.stderr)
        raise SystemExit(1)
