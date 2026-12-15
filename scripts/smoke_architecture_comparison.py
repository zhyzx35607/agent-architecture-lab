#!/usr/bin/env python3
"""Exercise the architecture comparison API through a real Workflow Studio server."""

from __future__ import annotations

from http.client import HTTPConnection
import json
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import ConsoleMessage, Error, Response, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
ARCHITECTURE_IDS = ("01-stategraph-agent", "02-agent-handoff-runtime")
CATEGORY_KEYS = {"components", "flow", "memory", "tools"}
UNDOCUMENTED_MARKER = "README 未说明"
SAMPLE_METRIC_LABELS = {
    "completion_status": "完成状态",
    "output_correctness": "产物正确性",
    "elapsed_ms": "实测耗时",
    "tool_calls": "工具调用",
    "execution_steps": "执行步骤",
    "event_count": "事件数",
    "model_calls": "模型调用",
    "estimated_cost": "估算费用",
}


def _request(url: str, method: str = "GET", path: str = "/") -> tuple[int, bytes]:
    parsed = urlsplit(url)
    connection = HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _start_server(directory: Path) -> tuple[subprocess.Popen[str], str]:
    process = subprocess.Popen(
        [
            sys.executable, "-m", "workflow_studio", "serve",
            "--directory", str(directory), "--port", "0",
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

    def read_startup_output() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            startup_output.put(line)
        startup_output.put(None)

    Thread(target=read_startup_output, daemon=True).start()
    deadline = monotonic() + 10
    output: list[str] = []
    try:
        while monotonic() < deadline:
            try:
                line = startup_output.get(timeout=min(0.1, deadline - monotonic()))
            except Empty:
                if process.poll() is not None:
                    raise RuntimeError("Workflow Studio exited before announcing its address: " + "".join(output))
                continue
            if line is None:
                break
            output.append(line)
            match = re.search(r"https?://[^\s]+", line)
            if match:
                return process, match.group(0).rstrip("/")
        raise RuntimeError("Workflow Studio did not announce its address: " + "".join(output))
    except Exception:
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
        process.wait()


def _json_request(url: str, path: str) -> object:
    status, body = _request(url, "GET", path)
    if status != 200:
        raise RuntimeError(f"GET {path} returned HTTP {status}: {body.decode('utf-8', errors='replace')}")
    try:
        return json.loads(body)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"GET {path} did not return valid JSON") from error


def _normalise_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _plain_markdown(value: str) -> str:
    value = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value)
    return _normalise_text(value.replace("**", "").replace("__", "").replace("`", ""))


def _catalog_summary(architecture_id: str) -> str:
    catalog = (ROOT / "README.md").read_text(encoding="utf-8")
    row_pattern = re.compile(r"^\s*\|\s*\[[^\]]+\]\(([^)]+)\)\s*\|\s*([^|]+)\|\s*([^|]+)\|")
    for line in catalog.splitlines():
        match = row_pattern.match(line)
        if not match:
            continue
        destination, theme, capabilities = match.groups()
        if destination.strip().strip("/") == architecture_id:
            return _normalise_text(f"{theme.strip()}，{capabilities.strip()}")
    raise RuntimeError(f"Root README catalog is missing {architecture_id}")


def _category_strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for entry in value for item in _category_strings(entry)]
    if isinstance(value, dict):
        return [item for entry in value.values() for item in _category_strings(entry)]
    return []


def _category_is_documented(category: str, readme: str) -> bool:
    signals = {
        "components": ("StateGraph", "Agent", "Runtime", "Tool", "节点", "工具"),
        "flow": ("交接", "流程", "顺序", "执行", "路由", "handoff", "route"),
        "memory": ("记忆", "状态", "检查点", "checkpoint", "上下文"),
        "tools": ("工具", "tool", "callable", "工具调用"),
    }
    lowered = readme.casefold()
    return any(signal.casefold() in lowered for signal in signals[category])


def _assert_readme_content(architecture_id: str, detail: object) -> None:
    if not isinstance(detail, dict):
        raise RuntimeError(f"Comparison detail for {architecture_id} is not an object")
    relative_readme_path = f"{architecture_id}/README.md"
    readme_path = ROOT / relative_readme_path
    readme = readme_path.read_text(encoding="utf-8")
    if detail.get("id") != architecture_id:
        raise RuntimeError(f"Comparison detail did not preserve architecture id {architecture_id}")

    source_files = detail.get("source_files")
    if not isinstance(source_files, list) or relative_readme_path not in source_files:
        raise RuntimeError(f"Comparison detail for {architecture_id} omitted {relative_readme_path}")

    summary = detail.get("summary")
    expected_summary = _catalog_summary(architecture_id)
    if not isinstance(summary, str) or _normalise_text(summary) != expected_summary:
        raise RuntimeError(f"Comparison summary for {architecture_id} did not match its root README catalog row")

    for category in CATEGORY_KEYS:
        if category not in detail:
            raise RuntimeError(f"Comparison detail for {architecture_id} omitted the {category} category")
        values = _category_strings(detail[category])
        if not values:
            if _category_is_documented(category, readme):
                raise RuntimeError(f"Comparison detail for {architecture_id} omitted documented {category} details")
            continue
        for value in values:
            if not value.strip():
                raise RuntimeError(f"Comparison detail for {architecture_id} has an empty {category} value")
            if value.strip() == UNDOCUMENTED_MARKER:
                if _category_is_documented(category, readme):
                    raise RuntimeError(f"{architecture_id} marks documented {category} details as undocumented")
            elif _plain_markdown(value) not in _plain_markdown(readme):
                raise RuntimeError(f"A {category} detail for {architecture_id} did not match its current README")


def _verify_comparison(url: str) -> dict[str, object]:
    status, home_page = _request(url, "GET", "/")
    if status != 200 or b'href="/architecture-compare"' not in home_page or "方案并排比较".encode() not in home_page:
        raise RuntimeError("Workflow Studio home page is missing the architecture comparison entry")

    status, comparison_page = _request(url, "GET", "/architecture-compare")
    if status != 200 or "架构方案比较".encode() not in comparison_page:
        raise RuntimeError("The architecture comparison page did not load")

    architectures = _json_request(url, "/api/architectures")
    if not isinstance(architectures, dict) or not isinstance(architectures.get("architectures"), list):
        raise RuntimeError("Architecture listing is not an object containing an architectures array")
    listed_ids = {
        item.get("id") for item in architectures["architectures"] if isinstance(item, dict)
    }
    missing_ids = set(ARCHITECTURE_IDS) - listed_ids
    if missing_ids:
        raise RuntimeError(f"Architecture listing is missing: {', '.join(sorted(missing_ids))}")

    query = urlencode({"first": ARCHITECTURE_IDS[0], "second": ARCHITECTURE_IDS[1]})
    result = _json_request(url, f"/api/architectures/compare?{query}")
    if not isinstance(result, dict):
        raise RuntimeError("Architecture comparison is not a JSON object")
    first = result.get("first")
    second = result.get("second")
    _assert_readme_content(ARCHITECTURE_IDS[0], first)
    _assert_readme_content(ARCHITECTURE_IDS[1], second)

    differences = result.get("differences")
    if not isinstance(differences, list):
        raise RuntimeError("Architecture comparison does not contain a differences array")
    rows = {row.get("key"): row for row in differences if isinstance(row, dict)}
    missing_categories = CATEGORY_KEYS - rows.keys()
    if missing_categories:
        raise RuntimeError(f"Architecture comparison omitted categories: {', '.join(sorted(missing_categories))}")

    for category in CATEGORY_KEYS:
        row = rows[category]
        if row.get("first") != first.get(category) or row.get("second") != second.get(category):
            raise RuntimeError(f"Comparison row {category} did not match its README-backed details")
        if row.get("changed") is not (row.get("first") != row.get("second")):
            raise RuntimeError(f"Comparison row {category} has an incorrect changed flag")

    if not any(row.get("first") != row.get("second") for row in rows.values()):
        raise RuntimeError("Architecture comparison did not expose any actual differences")

    print(
        "HTTP API 已核验两个方案的组件、流程、记忆和工具数据与各自 README 一致："
        f"{ARCHITECTURE_IDS[0]}、{ARCHITECTURE_IDS[1]}。"
    )
    return result


def _verify_sample_run(url: str) -> dict[str, object]:
    sample = _json_request(url, "/api/architecture-sample-run")
    if not isinstance(sample, dict) or sample.get("architectures") != list(ARCHITECTURE_IDS):
        raise RuntimeError("Local sample run did not contain the expected architecture pair")
    if sample.get("task") != "local-file-sort" or sample.get("winner") is not None:
        raise RuntimeError("Local sample run did not preserve its task and non-ranking result")

    results = sample.get("results")
    if not isinstance(results, dict):
        raise RuntimeError("Local sample run did not contain per-architecture results")
    for architecture_id in ARCHITECTURE_IDS:
        result = results.get(architecture_id)
        if not isinstance(result, dict):
            raise RuntimeError(f"Local sample run omitted {architecture_id}")
        if result.get("completion_status") != "已完成" or result.get("output_correctness") != "正确":
            raise RuntimeError(f"Local sample run has unexpected completion or correctness for {architecture_id}")
        if not isinstance(result.get("elapsed_ms"), (int, float)) or result["elapsed_ms"] <= 0:
            raise RuntimeError(f"Local sample run omitted measured latency for {architecture_id}")
        if "estimated_cost" in result:
            raise RuntimeError(f"Local sample run must not invent an estimated cost for {architecture_id}")

    print(
        "HTTP API 已核验本地样例的两份实测结果及费用缺失语义："
        f"{ARCHITECTURE_IDS[0]}、{ARCHITECTURE_IDS[1]}。"
    )
    return sample


def _browser_value(value: object) -> object:
    if value is None or value == "" or value == []:
        return "暂无资料。"
    if isinstance(value, list):
        return [
            item if isinstance(item, str) else json.dumps(item, ensure_ascii=False, indent=2)
            for item in value
        ]
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, indent=2)
    return str(value)


def _verify_browser(
    url: str,
    expected_comparison: dict[str, object],
    expected_sample: dict[str, object],
) -> None:
    browser_errors: list[str] = []

    def record_console_error(message: ConsoleMessage) -> None:
        if message.type == "error":
            browser_errors.append(f"console.error: {message.text}")

    def record_page_error(error: Error) -> None:
        browser_errors.append(f"pageerror: {error}")

    def record_server_error(response: Response) -> None:
        if 500 <= response.status < 600:
            browser_errors.append(f"HTTP {response.status}: {response.url}")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = None
        try:
            context = browser.new_context()
            page = context.new_page()
            page.on("console", record_console_error)
            page.on("pageerror", record_page_error)
            page.on("response", record_server_error)

            response = page.goto(f"{url}/architecture-compare", wait_until="domcontentloaded")
            if response is None or response.status != 200:
                status = "no response" if response is None else str(response.status)
                raise RuntimeError(f"Browser navigation to the comparison page returned {status}")

            page.wait_for_function(
                "() => document.querySelectorAll('#sample-metrics .sample-card').length === 2"
            )
            sample_cards = page.locator("#sample-metrics .sample-card").evaluate_all(
                "cards => Object.fromEntries(cards.map(card => ["
                "card.querySelector('code').textContent.trim(), "
                "Object.fromEntries([...card.querySelectorAll('.sample-metric')].map(metric => ["
                "metric.querySelector('dt').textContent.trim(), "
                "metric.querySelector('dd').textContent.trim()]))]))"
            )
            sample_results = expected_sample.get("results")
            if not isinstance(sample_results, dict):
                raise RuntimeError("Expected sample API response omitted per-architecture results")
            for architecture_id in ARCHITECTURE_IDS:
                displayed = sample_cards.get(architecture_id)
                result = sample_results.get(architecture_id)
                if not isinstance(displayed, dict) or not isinstance(result, dict):
                    raise RuntimeError(f"Browser did not display local sample metrics for {architecture_id}")
                for key, label in SAMPLE_METRIC_LABELS.items():
                    value = displayed.get(label)
                    raw = result.get(key)
                    if key == "estimated_cost":
                        expected_value = "未采集"
                    elif raw is None:
                        expected_value = "未提供"
                    elif key == "elapsed_ms":
                        expected_value = f"{raw:,.2f} ms"
                    else:
                        expected_value = str(raw)
                    if value != expected_value:
                        raise RuntimeError(
                            f"Browser sample metric {label} for {architecture_id} was {value!r}, "
                            f"expected {expected_value!r}"
                        )

            first_select = page.locator("#first")
            second_select = page.locator("#second")
            first_select.wait_for(state="visible")
            second_select.wait_for(state="visible")
            page.wait_for_function(
                "() => document.querySelectorAll('#first option').length > 1 "
                "&& document.querySelectorAll('#second option').length > 1"
            )

            first_options = first_select.locator("option").evaluate_all(
                "options => options.map(option => option.value)"
            )
            second_options = second_select.locator("option").evaluate_all(
                "options => options.map(option => option.value)"
            )
            for architecture_id in ARCHITECTURE_IDS:
                if architecture_id not in first_options or architecture_id not in second_options:
                    raise RuntimeError(f"Browser selectors omitted architecture {architecture_id}")

            # Switch through the reverse pair before returning to the expected pair.
            first_select.select_option(ARCHITECTURE_IDS[1])
            second_select.select_option(ARCHITECTURE_IDS[0])
            page.wait_for_function(
                "() => document.getElementById('status').textContent.startsWith('已比较 ')"
            )
            first_select.select_option(ARCHITECTURE_IDS[0])
            second_select.select_option(ARCHITECTURE_IDS[1])

            if first_select.input_value() != ARCHITECTURE_IDS[0]:
                raise RuntimeError("Browser first selector did not retain the selected architecture")
            if second_select.input_value() != ARCHITECTURE_IDS[1]:
                raise RuntimeError("Browser second selector did not retain the selected architecture")
            if first_select.input_value() == second_select.input_value():
                raise RuntimeError("Browser selectors did not select two different architectures")

            def is_expected_compare(response: Response) -> bool:
                parsed = urlsplit(response.url)
                parameters = parse_qs(parsed.query)
                return (
                    parsed.path == "/api/architectures/compare"
                    and parameters.get("first") == [ARCHITECTURE_IDS[0]]
                    and parameters.get("second") == [ARCHITECTURE_IDS[1]]
                    and response.status == 200
                )

            with page.expect_response(is_expected_compare) as comparison_response:
                page.get_by_role("button", name="比较方案").click()
            browser_comparison = comparison_response.value.json()
            if browser_comparison != expected_comparison:
                raise RuntimeError("Browser comparison request did not match the HTTP API comparison result")

            page.wait_for_function(
                "() => document.getElementById('status').textContent.startsWith('已比较 ')"
            )
            expected_status = (
                f"已比较 {expected_comparison['first']['name']} 与 "
                f"{expected_comparison['second']['name']}。"
            )
            status_text = page.locator("#status").inner_text().strip()
            if status_text != expected_status:
                raise RuntimeError(f"Browser status did not confirm the comparison: {status_text!r}")

            if not page.locator("#results-section").is_visible():
                raise RuntimeError("Browser comparison results were not displayed")
            metric_notice = page.locator("#metric-availability-note")
            if not metric_notice.is_visible():
                raise RuntimeError("Browser did not display the missing cost and latency notice")
            notice_text = metric_notice.inner_text()
            for phrase in ("成本", "延迟", "零成本", "当前选择"):
                if phrase not in notice_text:
                    raise RuntimeError(f"Missing-metric notice omitted {phrase!r}")

            displayed_groups = page.locator("#differences .group").evaluate_all(
                "groups => groups.map(group => ({"
                "label: group.querySelector('h3').textContent.trim(), "
                "changed: [...group.querySelectorAll('.group-value')].map(cell => cell.classList.contains('changed')), "
                "values: [...group.querySelectorAll('.group-value')].map(cell => {"
                "const list = cell.querySelector('ul'); "
                "return list ? [...list.querySelectorAll('li')].map(item => item.textContent) "
                ": cell.textContent.trim();"
                "})"
                "}))"
            )
            displayed_by_label = {group["label"]: group["values"] for group in displayed_groups}
            differences = expected_comparison.get("differences")
            if not isinstance(differences, list):
                raise RuntimeError("Expected API comparison did not contain category differences")
            for difference in differences:
                label = difference.get("label")
                expected_values = [
                    _browser_value(difference.get("first")),
                    _browser_value(difference.get("second")),
                ]
                if displayed_by_label.get(label) != expected_values:
                    raise RuntimeError(f"Browser comparison values did not match API category {label!r}")
                expected_highlight = bool(difference.get("changed"))
                displayed_highlights = next(
                    group["changed"] for group in displayed_groups if group["label"] == label
                )
                if displayed_highlights != [expected_highlight, expected_highlight]:
                    raise RuntimeError(f"Browser difference highlighting did not match API category {label!r}")

            if browser_errors:
                raise RuntimeError("Browser reported errors: " + "; ".join(browser_errors))
        finally:
            try:
                if context is not None:
                    context.close()
            finally:
                browser.close()

    if browser_errors:
        raise RuntimeError("Browser reported errors: " + "; ".join(browser_errors))

    print(
        "Chromium 已反向切换后选择两个方案并比较；页面四类数据与 HTTP API 一致："
        f"{ARCHITECTURE_IDS[0]}、{ARCHITECTURE_IDS[1]}。"
    )
    print("Chromium 已核验两份本地样例指标、未采集费用提示及差异高亮。")


def main() -> None:
    with TemporaryDirectory(prefix="workflow-architecture-comparison-smoke-") as temporary:
        process, url = _start_server(Path(temporary))
        print(f"真实 Workflow Studio 服务已启动：{url}")
        try:
            comparison = _verify_comparison(url)
            sample = _verify_sample_run(url)
            _verify_browser(url, comparison, sample)
        finally:
            _stop_server(process)

    print("架构方案并排比较 API 与 Chromium UI 冒烟检查通过。")


if __name__ == "__main__":
    main()
