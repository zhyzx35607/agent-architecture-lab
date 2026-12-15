#!/usr/bin/env python3
"""Verify architecture comparison report downloads in a real browser."""

from __future__ import annotations

import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
PROJECT_DIRECTORY = "project-data"
ARCHITECTURE_IDS = ("01-stategraph-agent", "02-agent-handoff-runtime")
ARCHITECTURE_NAMES = ("01 状态图 Agent", "02 Agent 交接运行时")


def _redact(value: str, base_url: str, temporary: Path) -> str:
    return value.replace(str(temporary), "<temporary-directory>").replace(
        base_url, "<workflow-studio>"
    )


def _start_server(directory: Path) -> tuple[subprocess.Popen[str], str, list[str]]:
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "workflow_studio",
            "serve",
            "--directory",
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
    startup_output: Queue[str | None] = Queue()
    server_output: list[str] = []

    def read_output() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            server_output.append(line)
            startup_output.put(line)
        startup_output.put(None)

    Thread(target=read_output, daemon=True).start()
    deadline = monotonic() + 15
    output: list[str] = []
    try:
        while monotonic() < deadline:
            try:
                line = startup_output.get(timeout=min(0.1, deadline - monotonic()))
            except Empty:
                if process.poll() is not None:
                    raise RuntimeError(
                        "Workflow Studio exited before announcing its address: "
                        + "".join(output)
                    )
                continue
            if line is None:
                break
            output.append(line)
            match = re.search(r"https?://[^\s]+", line)
            if match:
                return process, match.group(0).rstrip("/.,)"), server_output
        raise RuntimeError(
            "Workflow Studio did not announce its address within 15 seconds: "
            + "".join(output)
        )
    except BaseException:
        _stop_server(process)
        raise


def _stop_server(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _json_request(base_url: str, path: str) -> object:
    try:
        with urlopen(base_url + path, timeout=10) as response:
            status = response.status
            body = response.read()
    except HTTPError as error:
        status = error.code
        body = error.read()
    if status != 200:
        raise RuntimeError(
            f"GET {path} returned HTTP {status}: "
            + body.decode("utf-8", errors="replace")
        )
    try:
        return json.loads(body)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"GET {path} did not return valid JSON") from error


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def _find_chromium() -> Path | None:
    configured_binary = os.environ.get("CHROME_BIN")
    if configured_binary:
        candidate = Path(configured_binary).expanduser()
        if candidate.is_file():
            return candidate
    for executable in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        resolved = shutil.which(executable)
        if resolved:
            return Path(resolved)

    roots = [
        Path.home() / ".cache" / "ms-playwright",
        Path.home() / "Library" / "Caches" / "ms-playwright",
    ]
    configured_root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured_root and configured_root != "0":
        roots.insert(0, Path(configured_root).expanduser())
    if os.environ.get("LOCALAPPDATA"):
        roots.append(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright")
    patterns = (
        "chromium-*/chrome-linux*/chrome",
        "chromium-*/chrome-linux*/headless_shell",
        "chromium-*/chrome-win*/chrome.exe",
        "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
        "chromium_headless_shell-*/chrome-linux*/headless_shell",
        "chromium_headless_shell-*/chrome-win*/headless_shell.exe",
        "chromium_headless_shell-*/chrome-mac*/headless_shell",
    )
    for root in roots:
        for pattern in patterns:
            for candidate in sorted(root.glob(pattern), reverse=True):
                if candidate.is_file():
                    return candidate
    return None


def _string_values(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for entry in value for item in _string_values(entry)]
    if isinstance(value, dict):
        return [item for entry in value.values() for item in _string_values(entry)]
    return []


def _difference_probe(comparison: dict[str, object]) -> str:
    differences = comparison.get("differences")
    _require(isinstance(differences, list), "Comparison response omitted differences")
    for difference in differences:
        if not isinstance(difference, dict) or not difference.get("changed"):
            continue
        first_values = _string_values(difference.get("first"))
        second_values = set(_string_values(difference.get("second")))
        for value in first_values:
            if value.strip() and value not in second_values:
                return value.strip()
        for value in _string_values(difference.get("second")):
            if value.strip() and value not in first_values:
                return value.strip()
    raise RuntimeError("Comparison response did not contain a concrete differing value")


def _validate_download(
    report_path: Path,
    suggested_filename: str,
    comparison: dict[str, object],
    notice_text: str,
) -> str:
    _require(suggested_filename.lower().endswith(".md"), "Report download was not a Markdown file")
    try:
        report = report_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise RuntimeError(f"Report download was not valid UTF-8: {error}") from None
    _require(bool(report.strip()), "Downloaded report was empty")
    for name in ARCHITECTURE_NAMES:
        _require(name in report, f"Downloaded report omitted architecture name {name!r}")
    probe = _difference_probe(comparison)
    _require(probe in report, "Downloaded report omitted the displayed architecture difference")
    for phrase in ("成本", "延迟", "零成本", "当前选择"):
        _require(phrase in notice_text, f"Visible missing-metric notice omitted {phrase!r}")
        _require(phrase in report, f"Downloaded report omitted missing-metric information {phrase!r}")
    return report


def _verify_browser_download(
    base_url: str,
    project_directory: Path,
    download_directory: Path,
    expected_comparison: dict[str, object],
) -> None:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Playwright is required for this smoke test; install it before running."
        ) from error

    executable = _find_chromium()
    _require(
        executable is not None,
        "No Chromium found; set CHROME_BIN or PLAYWRIGHT_BROWSERS_PATH.",
    )
    browser_errors: list[str] = []
    export_responses: list[object] = []

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                executable_path=str(executable),
            )
            try:
                page = browser.new_page(accept_downloads=True)
                page.on(
                    "console",
                    lambda message: browser_errors.append(
                        f"console.error: {message.text}"
                    )
                    if message.type == "error"
                    else None,
                )
                page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))

                def record_response(response: object) -> None:
                    if response.status >= 500:
                        browser_errors.append(f"HTTP {response.status}: {response.url}")
                    export_responses.append(response)

                page.on("response", record_response)
                response = page.goto(
                    f"{base_url}/architecture-compare",
                    wait_until="domcontentloaded",
                )
                _require(
                    response is not None and response.status == 200,
                    "Chromium could not open the architecture comparison page",
                )
                page.locator("#first").wait_for(state="visible", timeout=10000)
                page.wait_for_function(
                    "() => [...document.querySelectorAll('#first option')].some(option => option.value) "
                    "&& [...document.querySelectorAll('#second option')].some(option => option.value)"
                )
                page.locator("#first").select_option(ARCHITECTURE_IDS[0])
                page.locator("#second").select_option(ARCHITECTURE_IDS[1])
                compare_parameters = urlencode(
                    {"first": ARCHITECTURE_IDS[0], "second": ARCHITECTURE_IDS[1]}
                )
                comparison_path = "/api/architectures/compare?" + compare_parameters

                def is_expected_comparison(candidate: object) -> bool:
                    parsed = urlsplit(candidate.url)
                    parameters = parse_qs(parsed.query)
                    return (
                        parsed.path == "/api/architectures/compare"
                        and parameters.get("first") == [ARCHITECTURE_IDS[0]]
                        and parameters.get("second") == [ARCHITECTURE_IDS[1]]
                        and candidate.status == 200
                    )

                with page.expect_response(is_expected_comparison) as comparison_response:
                    page.get_by_role("button", name="比较方案").click()
                browser_comparison = comparison_response.value.json()
                _require(
                    browser_comparison == expected_comparison,
                    "Browser comparison result did not match the Workflow Studio API",
                )
                page.wait_for_function(
                    "() => !document.getElementById('results-section').hidden"
                )

                pair_text = page.locator("#pair-head").inner_text()
                for name in ARCHITECTURE_NAMES:
                    _require(name in pair_text, f"Comparison page omitted architecture name {name!r}")
                difference_probe = _difference_probe(expected_comparison)
                _require(
                    difference_probe in page.locator("#differences").inner_text(),
                    "Comparison page did not display the expected architecture difference",
                )
                metric_notice = page.locator("#metric-availability-note")
                _require(metric_notice.is_visible(), "Missing-metric notice was not displayed")
                notice_text = metric_notice.inner_text()
                for phrase in ("成本", "延迟", "零成本", "当前选择"):
                    _require(phrase in notice_text, f"Missing-metric notice omitted {phrase!r}")

                export_link = page.get_by_role("link", name="Markdown")
                export_link.wait_for(state="visible", timeout=10000)
                export_url = urlsplit(export_link.get_attribute("href") or "")
                export_parameters = parse_qs(export_url.query)
                _require(
                    export_url.path == "/api/architectures/compare/export"
                    and export_parameters.get("first") == [ARCHITECTURE_IDS[0]]
                    and export_parameters.get("second") == [ARCHITECTURE_IDS[1]]
                    and export_parameters.get("format") == ["markdown"],
                    "Markdown link did not target the current comparison export",
                )
                before_export = _snapshot(project_directory)
                with page.expect_download(timeout=15000) as download_info:
                    export_link.click()
                download = download_info.value
                report_path = download_directory / "comparison-report.md"
                download.save_as(report_path)
                report = _validate_download(
                    report_path,
                    download.suggested_filename,
                    expected_comparison,
                    notice_text,
                )

                matching_responses = [
                    item for item in export_responses if item.url == download.url
                ]
                _require(
                    bool(matching_responses),
                    "Could not inspect the comparison export HTTP response",
                )
                export_response = matching_responses[-1]
                _require(export_response.status == 200, "Comparison export response was not HTTP 200")
                headers = export_response.all_headers()
                content_type = headers.get("content-type", "").lower()
                content_disposition = headers.get("content-disposition", "").lower()
                _require(
                    "text/markdown" in content_type or "text/plain" in content_type,
                    "Comparison export response had an unexpected Content-Type",
                )
                _require(
                    "attachment" in content_disposition,
                    "Comparison export response did not include an attachment disposition",
                )
                _require(
                    _snapshot(project_directory) == before_export,
                    "Export modified or created files in the project data directory",
                )
                _require(not browser_errors, "Browser errors: " + "; ".join(browser_errors))
                print(
                    "Chromium downloaded the comparison report "
                    f"({len(report)} characters, {download.suggested_filename}); "
                    "response headers and project-data snapshot are valid."
                )
            finally:
                browser.close()
    except PlaywrightError as error:
        raise RuntimeError(f"Chromium comparison report export failed: {error}") from None


def _server_error_lines(lines: list[str], base_url: str, temporary: Path) -> list[str]:
    matcher = re.compile(r"traceback|unhandled|\b(error|critical|exception)\b", re.IGNORECASE)
    return [_redact(line.rstrip(), base_url, temporary) for line in lines if matcher.search(line)]


def main() -> None:
    with TemporaryDirectory(prefix="architecture-comparison-report-export-smoke-") as temporary_name:
        temporary = Path(temporary_name)
        project_directory = temporary / PROJECT_DIRECTORY
        project_directory.mkdir()
        download_directory = temporary / "downloads"
        download_directory.mkdir()
        process, base_url, server_output = _start_server(project_directory)
        print("Real Workflow Studio CLI service started with an isolated project directory.")
        try:
            query = urlencode(
                {"first": ARCHITECTURE_IDS[0], "second": ARCHITECTURE_IDS[1]}
            )
            comparison = _json_request(
                base_url,
                "/api/architectures/compare?" + query,
            )
            _require(isinstance(comparison, dict), "Comparison API did not return an object")
            _require(
                tuple(comparison.get(key, {}).get("id") for key in ("first", "second"))
                == ARCHITECTURE_IDS,
                "Comparison API returned unexpected architecture identifiers",
            )
            names = tuple(
                comparison.get(key, {}).get("name") for key in ("first", "second")
            )
            _require(names == ARCHITECTURE_NAMES, "Comparison API returned unexpected Chinese names")
            _verify_browser_download(
                base_url,
                project_directory,
                download_directory,
                comparison,
            )
        finally:
            _stop_server(process)
            print("Workflow Studio CLI service stopped.")
        server_errors = _server_error_lines(server_output, base_url, temporary)
        _require(not server_errors, "Server errors: " + "; ".join(server_errors))
    print("Architecture comparison report export smoke test passed.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"Architecture comparison report export smoke test failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
