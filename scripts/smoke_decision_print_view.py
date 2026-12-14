#!/usr/bin/env python3
"""通过真实 Workflow Studio 服务和 Chromium 验证架构决策打印页。"""

from __future__ import annotations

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
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from playwright.sync_api import ConsoleMessage, Error, Response, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
ARCHITECTURE_IDS = ("01-stategraph-agent", "02-agent-handoff-runtime")
DIMENSIONS = ("components", "flow")
CONCLUSION = "打印页冒烟检查优先采用控制流程更清晰的方案。"
RATIONALE = "交接边界明确，且工具调用路径更便于审计。"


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


def _create_decision(base_url: str) -> dict:
    payload = {
        "first": ARCHITECTURE_IDS[0],
        "second": ARCHITECTURE_IDS[1],
        "selected": ARCHITECTURE_IDS[1],
        "dimensions": list(DIMENSIONS),
        "conclusion": CONCLUSION,
        "rationale": RATIONALE,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        base_url + "/api/architecture-decisions",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            status = response.status
            response_body = response.read()
    except HTTPError as error:
        status = error.code
        response_body = error.read()
    if status != 201:
        raise RuntimeError(
            f"创建架构决策失败：HTTP {status}："
            f"{response_body.decode('utf-8', errors='replace')}"
        )
    try:
        result = json.loads(response_body)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"创建架构决策未返回有效 JSON：{error}") from None
    record = result.get("decision") if isinstance(result, dict) else None
    if not isinstance(record, dict) or not isinstance(record.get("id"), str):
        raise RuntimeError("创建架构决策后没有收到记录编号")
    return record


def _nested_text(value: object) -> list[str]:
    if isinstance(value, dict):
        return [text for item in value.values() for text in _nested_text(item)]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _nested_text(item)]
    if value is None or value == "":
        return []
    return [str(value)]


def _visible_locator(page, description: str, selectors: tuple[str, ...]):
    for selector in selectors:
        locator = page.locator(selector)
        for index in range(locator.count()):
            candidate = locator.nth(index)
            if candidate.is_visible():
                return candidate
    raise RuntimeError(f"打印页缺少可见的{description}控件")


def _verify_browser(base_url: str, record: dict) -> None:
    browser_errors: list[str] = []
    record_id = record["id"]
    detail_path = f"/architecture-decisions/{record_id}"
    print_path = f"{detail_path}/print"

    def record_console_error(message: ConsoleMessage) -> None:
        if message.type == "error":
            browser_errors.append(f"console.error: {message.text}")

    def record_page_error(error: Error) -> None:
        browser_errors.append(f"pageerror: {error}")

    def record_server_error(response: Response) -> None:
        if response.status >= 500:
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

            response = page.goto(
                base_url + "/architecture-decisions", wait_until="domcontentloaded"
            )
            if response is None or response.status != 200:
                status = "无响应" if response is None else str(response.status)
                raise RuntimeError(f"浏览器打开决策列表失败：HTTP {status}")

            detail_link = page.locator(f'a[href="{detail_path}"]')
            try:
                detail_link.wait_for(state="visible", timeout=10000)
            except Error:
                raise RuntimeError("决策列表没有显示刚创建记录的详情链接") from None
            with page.expect_navigation(wait_until="domcontentloaded") as navigation:
                detail_link.click()
            response = navigation.value
            if response is None or response.status != 200:
                status = "无响应" if response is None else str(response.status)
                raise RuntimeError(f"浏览器打开决策详情失败：HTTP {status}")
            page.wait_for_url(re.compile(rf".*/{re.escape(record_id)}$"))
            page.locator("#detail-heading").wait_for(state="visible")

            print_link = page.locator(f'a[href="{print_path}"]')
            if print_link.count() == 0:
                print_link = page.get_by_role("link", name=re.compile("打印"))
            try:
                print_link.first.wait_for(state="visible", timeout=10000)
            except Error:
                raise RuntimeError("决策详情页没有显示打印视图入口") from None
            with page.expect_navigation(wait_until="domcontentloaded") as navigation:
                print_link.first.click()
            response = navigation.value
            if response is None or response.status != 200:
                status = "无响应" if response is None else str(response.status)
                raise RuntimeError(f"浏览器打开打印视图失败：HTTP {status}")
            page.wait_for_url(re.compile(rf".*/{re.escape(record_id)}/print$"))

            if urlsplit(page.url).path != print_path:
                raise RuntimeError(f"打印入口没有打开目标打印页：{page.url}")

            title = page.title()
            heading = page.locator("h1").first
            if heading.count() == 0:
                raise RuntimeError("打印页没有可见的标题")
            heading_text = heading.inner_text().strip()
            if not heading.is_visible() or not heading_text:
                raise RuntimeError("打印页标题不可见或为空")
            if "架构决策记录" not in title and "架构决策记录" not in heading_text:
                raise RuntimeError(
                    f"打印页标题不正确：title={title!r}, heading={heading_text!r}"
                )

            page_text = page.locator("body").inner_text()
            first = record.get("first", {})
            second = record.get("second", {})
            expected_text = [
                first.get("name", ""),
                first.get("id", ""),
                first.get("summary", ""),
                second.get("name", ""),
                second.get("id", ""),
                second.get("summary", ""),
                record.get("selected_id", ""),
                record.get("conclusion", ""),
                record.get("rationale", ""),
            ]
            selected = next(
                (
                    option.get("name", "")
                    for option in (first, second)
                    if option.get("id") == record.get("selected_id")
                ),
                "",
            )
            expected_text.append(selected)
            for row in record.get("dimensions", []):
                expected_text.append(row.get("label", ""))
                expected_text.extend(_nested_text(row.get("first")))
                expected_text.extend(_nested_text(row.get("second")))
            for expected in expected_text:
                if expected and expected not in page_text:
                    raise RuntimeError(f"打印页缺少已保存的决策内容：{expected}")

            navigation = _visible_locator(
                page,
                "导航",
                (
                    "nav",
                    '[role="navigation"]',
                    ".navigation",
                    ".back-link",
                    'a[href="/architecture-decisions"]',
                ),
            )
            actions = _visible_locator(
                page,
                "操作",
                (
                    ".actions",
                    ".toolbar",
                    "[data-print-hide]",
                    ".no-print",
                    ".screen-only",
                    "button",
                ),
            )
            page.emulate_media(media="print")
            if heading.evaluate("element => getComputedStyle(element).display") == "none":
                raise RuntimeError("打印介质下标题被隐藏")
            if navigation.is_visible():
                raise RuntimeError("打印介质下导航没有隐藏")
            if actions.is_visible():
                raise RuntimeError("打印介质下操作控件没有隐藏")

            if browser_errors:
                raise RuntimeError("打印页浏览器错误：" + "; ".join(browser_errors))
        finally:
            try:
                if context is not None:
                    context.close()
            finally:
                browser.close()


def main() -> None:
    with TemporaryDirectory(
        prefix="architecture-decision-print-smoke-",
        dir=os.environ.get("TMPDIR"),
    ) as temporary:
        process, base_url = _start_server(Path(temporary))
        print(f"真实 Workflow Studio 服务已启动：{base_url}")
        try:
            record = _create_decision(base_url)
            _verify_browser(base_url, record)
        finally:
            _stop_server(process)
            print("Workflow Studio 服务已停止。")
    print("架构决策打印页浏览器冒烟检查通过。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"架构决策打印页浏览器冒烟检查失败：{error}") from None
