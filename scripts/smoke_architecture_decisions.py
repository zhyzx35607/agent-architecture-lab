#!/usr/bin/env python3
"""使用真实 Workflow Studio 服务和 Chromium 验证架构决策记录流程。"""

from __future__ import annotations

from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import ConsoleMessage, Error, Request, Response, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
ARCHITECTURE_IDS = ("01-stategraph-agent", "02-agent-handoff-runtime")
DIMENSIONS = ("components", "flow")
CONCLUSION = "本次离线任务优先选择控制流程更清晰的方案。"
RATIONALE = "补充理由：现有输入需要显式交接，且工具调用边界更容易审计。"


def _start_server(directory: Path) -> tuple[subprocess.Popen[str], str]:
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
                    raise RuntimeError("Workflow Studio 启动前退出：" + "".join(output))
                continue
            if line is None:
                break
            output.append(line)
            match = re.search(r"https?://[^\s]+", line)
            if match:
                return process, match.group(0).rstrip("/")
        raise RuntimeError("Workflow Studio 未输出服务地址：" + "".join(output))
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


def _required_locator(page, description: str, *selectors: str):
    for selector in selectors:
        locator = page.locator(selector)
        if locator.count() > 0:
            return locator.first
    raise RuntimeError(f"页面缺少{description}控件（已检查：{', '.join(selectors)}）")


def _markdown_content_lines(value: object) -> list[str]:
    if isinstance(value, list):
        return [f"- {item}" for item in value] if value else ["- （无相关内容）"]
    return [f"- {value}" if value else "- （无相关内容）"]


def _verify_browser(url: str, temporary: Path) -> None:
    browser_errors: list[str] = []

    def record_console_error(message: ConsoleMessage) -> None:
        if message.type == "error":
            browser_errors.append(f"console.error: {message.text}")

    def record_page_error(error: Error) -> None:
        browser_errors.append(f"pageerror: {error}")

    def record_http_error(response: Response) -> None:
        if 400 <= response.status < 600:
            browser_errors.append(f"HTTP {response.status}: {response.url}")

    def record_request_failure(request: Request) -> None:
        failure = request.failure or "unknown failure"
        if (
            failure == "net::ERR_ABORTED"
            and urlsplit(request.url).path.endswith("/markdown")
        ):
            return
        browser_errors.append(
            f"requestfailed: {request.method} {request.url} ({failure})"
        )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = None
        try:
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            page.on("console", record_console_error)
            page.on("pageerror", record_page_error)
            page.on("response", record_http_error)
            page.on("requestfailed", record_request_failure)

            response = page.goto(f"{url}/architecture-compare", wait_until="domcontentloaded")
            if response is None or response.status != 200:
                status = "无响应" if response is None else str(response.status)
                raise RuntimeError(f"浏览器打开架构比较页失败：HTTP {status}")
            page.get_by_role("heading", name="架构方案并排比较").wait_for(state="visible")

            decisions_link = page.locator('a[href="/architecture-decisions"]')
            if decisions_link.count() != 1:
                raise RuntimeError("架构比较页缺少通往决策记录列表的链接")

            page.locator("#first").select_option(ARCHITECTURE_IDS[0])
            page.locator("#second").select_option(ARCHITECTURE_IDS[1])

            def is_comparison_response(candidate: Response) -> bool:
                parsed = urlsplit(candidate.url)
                return parsed.path == "/api/architectures/compare" and candidate.status == 200

            with page.expect_response(is_comparison_response) as comparison_response:
                page.get_by_role("button", name="比较方案", exact=True).click()
            comparison = comparison_response.value.json()
            if (comparison.get("first", {}).get("id"), comparison.get("second", {}).get("id")) != ARCHITECTURE_IDS:
                raise RuntimeError("浏览器比较没有提交预期的两个架构方案")
            page.locator("#results-section").wait_for(state="visible")
            comparison_cards = page.locator("#pair-head .architecture-summary")
            if comparison_cards.count() != 2:
                raise RuntimeError("比较页没有展示两个架构方案的信息卡片")
            for index, architecture in enumerate(
                (comparison["first"], comparison["second"])
            ):
                card_text = comparison_cards.nth(index).inner_text()
                for expected in (
                    architecture.get("name", ""),
                    architecture["id"],
                    architecture.get("summary") or "暂无方案摘要。",
                ):
                    if expected and expected not in card_text:
                        raise RuntimeError(
                            f"比较页第{index + 1}个方案卡片缺少信息：{expected}"
                        )

            for checkbox in page.locator(".decision-dimension").all():
                checkbox.uncheck()

            for dimension in DIMENSIONS:
                checkbox = page.locator(f'input[type="checkbox"][value="{dimension}"]')
                if checkbox.count() != 1:
                    raise RuntimeError(f"决策表单缺少比较维度：{dimension}")
                checkbox.check()
            for checkbox in page.locator(".decision-dimension").all():
                if checkbox.get_attribute("value") not in DIMENSIONS:
                    checkbox.uncheck()

            selected_id = ARCHITECTURE_IDS[1]
            selected_select = _required_locator(
                page,
                "所选方案",
                'select[name="selected_id"]',
                "#selected-architecture",
                "#selected-id",
            )
            if selected_select.evaluate("element => element.tagName") == "SELECT":
                selected_select.select_option(selected_id)
                selected_option_name = selected_select.locator(
                    "option:checked"
                ).inner_text()
                expected_selected_name = next(
                    architecture["name"]
                    for architecture in (comparison["first"], comparison["second"])
                    if architecture["id"] == selected_id
                )
                if selected_option_name != expected_selected_name:
                    raise RuntimeError("决策表单没有显示所选方案的名称")
            else:
                selected_radio = page.locator(
                    f'input[type="radio"][value="{selected_id}"]'
                )
                if selected_radio.count() != 1:
                    raise RuntimeError("所选方案控件没有第二个架构方案选项")
                selected_radio.check()

            _required_locator(
                page,
                "结论",
                "#conclusion",
                "#decision-conclusion",
                'textarea[name="conclusion"]',
                'input[name="conclusion"]',
            ).fill(CONCLUSION)
            _required_locator(
                page,
                "补充理由",
                "#rationale",
                "#decision-rationale",
                'textarea[name="rationale"]',
            ).fill(RATIONALE)

            save_button = _required_locator(
                page,
                "保存决策记录",
                "#save-decision",
                'button:has-text("保存决策")',
            )

            def is_save_response(candidate: Response) -> bool:
                request = candidate.request
                return (
                    request.method == "POST"
                    and urlsplit(candidate.url).path == "/api/architecture-decisions"
                )

            with page.expect_response(is_save_response) as save_response:
                save_button.click()
            saved = save_response.value
            if saved.status not in {200, 201}:
                raise RuntimeError(f"保存架构决策失败：HTTP {saved.status}")
            payload = saved.json()
            record = payload.get("decision", payload) if isinstance(payload, dict) else None
            if not isinstance(record, dict) or not isinstance(record.get("id"), str):
                raise RuntimeError("保存响应没有返回决策记录编号")
            record_id = record["id"]
            first = record.get("first")
            second = record.get("second")
            if not isinstance(first, dict) or not isinstance(second, dict):
                raise RuntimeError("保存的决策没有包含两个架构方案详情")
            if (first.get("id"), second.get("id"), record.get("selected_id")) != (
                ARCHITECTURE_IDS[0], ARCHITECTURE_IDS[1], selected_id
            ):
                raise RuntimeError("保存的决策没有保留比较方案和用户所选方案")
            rows = record.get("dimensions")
            if not isinstance(rows, list) or {row.get("key") for row in rows if isinstance(row, dict)} != set(DIMENSIONS):
                raise RuntimeError("保存的决策没有保留所选的两个比较维度")
            if record.get("conclusion") != CONCLUSION or record.get("rationale") != RATIONALE:
                raise RuntimeError("保存的决策没有保留填写的结论与补充理由")

            decisions_link.click()
            page.wait_for_url(re.compile(r".*/architecture-decisions/?$"))
            detail_link = page.locator(f'a[href*="{record_id}"]')
            detail_link.wait_for(state="visible")
            detail_href = detail_link.get_attribute("href") or ""
            if record_id not in detail_href:
                raise RuntimeError("决策列表中的详情链接没有指向刚保存的记录")
            detail_link.click()
            page.wait_for_url(re.compile(rf".*/architecture-decisions/.*/?{re.escape(record_id)}.*"))
            detail_heading = page.locator("#detail-heading")
            detail_heading.wait_for(state="visible")

            detail_text = page.locator("body").inner_text()
            selected_name = next(
                option["name"] for option in (first, second) if option["id"] == selected_id
            )
            if selected_name not in page.locator(".chosen").inner_text():
                raise RuntimeError(f"决策详情页没有显示所选方案：{selected_name}")
            for expected in (
                first.get("name", ""),
                first["id"],
                second.get("name", ""),
                second["id"],
                CONCLUSION,
                RATIONALE,
            ):
                if expected and expected not in detail_text:
                    raise RuntimeError(
                        f"决策详情页缺少内容：{expected}；实际内容：{detail_text!r}"
                    )
            for row in rows:
                if row.get("label") not in detail_text:
                    raise RuntimeError(f"决策详情页缺少比较维度：{row.get('label')}")

            download_link = _required_locator(
                page,
                "Markdown 下载链接",
                'a[download][href*="markdown"]',
                'a[href*="/markdown"]',
                'a:has-text("下载 Markdown")',
            )
            with page.expect_download() as download_info:
                download_link.click()
            download_path = temporary / "architecture-decision.md"
            download_info.value.save_as(download_path)
            markdown = download_path.read_text(encoding="utf-8")

            expected_markdown = [
                "# 架构决策记录",
                first.get("name", ""),
                first["id"],
                second.get("name", ""),
                second["id"],
                f"- 所选方案：{selected_name}（`{selected_id}`）",
                "## 维度比较",
                CONCLUSION,
                RATIONALE,
                "## 结论",
                "## 补充理由",
            ]
            for row in rows:
                expected_markdown.extend(
                    [
                        f"### {row['label']}",
                        f"**{first['name']}**",
                        *_markdown_content_lines(row.get("first")),
                        f"**{second['name']}**",
                        *_markdown_content_lines(row.get("second")),
                    ]
                )
            for expected in expected_markdown:
                if expected and expected not in markdown:
                    raise RuntimeError(f"下载的 Markdown 缺少已保存的比较内容：{expected}")

            if browser_errors:
                raise RuntimeError("浏览器错误：" + "; ".join(browser_errors))
        finally:
            try:
                if context is not None:
                    context.close()
            finally:
                browser.close()

    if browser_errors:
        raise RuntimeError("浏览器错误：" + "; ".join(browser_errors))
    print("真实 Chromium 已比较方案、选择维度并保存决策；详情页与 Markdown 下载均核验通过。")


def main() -> None:
    with TemporaryDirectory(prefix="workflow-architecture-decisions-smoke-") as temporary:
        temporary_path = Path(temporary)
        process, url = _start_server(temporary_path)
        print(f"真实 Workflow Studio 服务已启动：{url}（数据目录位于临时目录）")
        try:
            _verify_browser(url, temporary_path)
        finally:
            _stop_server(process)
            print("Workflow Studio 服务已停止。")
    print("架构决策记录端到端浏览器冒烟检查通过。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"架构决策记录浏览器冒烟检查失败：{error}") from None
