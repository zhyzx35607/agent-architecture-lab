#!/usr/bin/env python3
"""通过真实 Workflow Studio HTTP 服务验证架构决策分享页。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workflow_studio import make_server


ARCHITECTURE_IDS = ("01-stategraph-agent", "02-agent-handoff-runtime")
DIMENSIONS = ("components", "flow")
CONCLUSION = "离线分享冒烟检查优先采用控制流程更清晰的方案。"
RATIONALE = "真实交接边界明确，且工具调用路径更便于审计。"


def _request(base_url: str, method: str, path: str, payload=None):
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"} if body is not None else {}
    request = Request(base_url + path, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except HTTPError as error:
        return error.code, dict(error.headers), error.read()


def _json_request(base_url: str, method: str, path: str, payload=None, expected=200):
    status, _, body = _request(base_url, method, path, payload)
    if status != expected:
        raise RuntimeError(
            f"{method} {path} 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}"
        )
    try:
        return json.loads(body) if body else None
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{method} {path} 未返回有效 JSON：{error}") from None


def _validate_decision(decision: object, record_id: str) -> list[dict]:
    if not isinstance(decision, dict) or decision.get("id") != record_id:
        raise RuntimeError("决策 API 没有返回刚创建的决策记录")

    first = decision.get("first")
    second = decision.get("second")
    if not isinstance(first, dict) or not isinstance(second, dict):
        raise RuntimeError("决策 API 没有包含两个架构方案详情")
    if (first.get("id"), second.get("id")) != ARCHITECTURE_IDS:
        raise RuntimeError("决策 API 中的架构方案与创建请求不符")
    if decision.get("selected_id") != ARCHITECTURE_IDS[1]:
        raise RuntimeError("决策 API 没有保留最终选定的架构方案")

    dimensions = decision.get("dimensions")
    if not isinstance(dimensions, list):
        raise RuntimeError("决策 API 没有返回比较维度")
    dimension_keys = {
        row.get("key") for row in dimensions if isinstance(row, dict)
    }
    if dimension_keys != set(DIMENSIONS) or len(dimensions) != len(DIMENSIONS):
        raise RuntimeError("决策 API 中的比较维度与创建请求不符")
    if any(not row.get("label") for row in dimensions):
        raise RuntimeError("决策 API 中有比较维度缺少显示名称")
    if decision.get("conclusion") != CONCLUSION:
        raise RuntimeError("决策 API 没有保留结论")
    if decision.get("rationale") != RATIONALE:
        raise RuntimeError("决策 API 没有保留补充理由")
    return dimensions


def _dimension_values(value: object) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _dimension_values(item)]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _dimension_values(item)]
    if value is None or value == "":
        return []
    return [str(value)]


def _verify_share_page(base_url: str, record_id: str, decision: dict, dimensions: list[dict]):
    from playwright.sync_api import Error, sync_playwright

    browser_errors: list[str] = []
    share_path = f"/architecture-decisions/share/{record_id}"
    page_status, headers, html = _request(base_url, "GET", share_path)
    content_type = headers.get("Content-Type", "").lower()
    if page_status != 200 or "text/html" not in content_type:
        raise RuntimeError(
            f"分享页未返回 HTML（HTTP {page_status}, Content-Type: {content_type}）："
            f"{html.decode('utf-8', errors='replace')}"
        )

    def record_console_error(message):
        if message.type == "error":
            browser_errors.append(f"console.error: {message.text}")

    def record_page_error(error: Error):
        browser_errors.append(f"pageerror: {error}")

    def record_http_error(response):
        if 400 <= response.status < 600:
            browser_errors.append(f"HTTP {response.status}: {response.url}")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = None
        try:
            context = browser.new_context()
            context.grant_permissions(
                ["clipboard-read", "clipboard-write"], origin=base_url
            )
            page = context.new_page()
            page.on("console", record_console_error)
            page.on("pageerror", record_page_error)
            page.on("response", record_http_error)

            detail_path = f"/architecture-decisions/{record_id}"
            response = page.goto(base_url + detail_path, wait_until="domcontentloaded")
            if response is None or response.status != 200:
                status = "无响应" if response is None else str(response.status)
                raise RuntimeError(f"浏览器打开决策详情页失败：HTTP {status}")
            share_button = page.get_by_role("button", name="复制分享链接")
            try:
                share_button.wait_for(state="visible", timeout=10000)
            except Error:
                text = page.locator("body").inner_text()
                raise RuntimeError(f"决策详情页没有显示分享入口：{text!r}") from None
            share_button.click()
            try:
                page.get_by_role("status").filter(
                    has_text="分享链接已复制到剪贴板。"
                ).wait_for(timeout=5000)
                copied_link = page.evaluate("navigator.clipboard.readText()")
            except Error:
                raise RuntimeError("决策详情页未能复制分享链接到剪贴板") from None
            expected_share_url = base_url + share_path
            if copied_link != expected_share_url:
                raise RuntimeError(
                    f"剪贴板分享链接不正确：期望 {expected_share_url!r}，实际 {copied_link!r}"
                )

            response = page.goto(base_url + share_path, wait_until="domcontentloaded")
            if response is None or response.status != 200:
                status = "无响应" if response is None else str(response.status)
                raise RuntimeError(f"浏览器打开决策分享页失败：HTTP {status}")

            try:
                page.wait_for_function(
                    "expected => document.body && document.body.innerText.includes(expected)",
                    arg=CONCLUSION,
                    timeout=10000,
                )
            except Error:
                text = page.locator("body").inner_text()
                raise RuntimeError(f"分享页没有渲染决策内容：{text!r}") from None

            page_text = page.locator("body").inner_text()
            first = decision["first"]
            second = decision["second"]
            expected_text = [
                first.get("name", ""),
                second.get("name", ""),
                f"选定方案：{second.get('name', '')}",
                CONCLUSION, RATIONALE,
            ]
            for row in dimensions:
                expected_text.append(row["label"])
                expected_text.extend(_dimension_values(row.get("first")))
                expected_text.extend(_dimension_values(row.get("second")))
            for expected in expected_text:
                if expected and expected not in page_text:
                    raise RuntimeError(f"决策分享页缺少 API 中的内容：{expected}")

            if browser_errors:
                raise RuntimeError("分享页浏览器错误：" + "; ".join(browser_errors))
        finally:
            try:
                if context is not None:
                    context.close()
            finally:
                browser.close()


def main() -> None:
    payload = {
        "first": ARCHITECTURE_IDS[0],
        "second": ARCHITECTURE_IDS[1],
        "selected": ARCHITECTURE_IDS[1],
        "dimensions": list(DIMENSIONS),
        "conclusion": CONCLUSION,
        "rationale": RATIONALE,
    }

    with TemporaryDirectory(
        prefix="architecture-decision-share-smoke-",
        dir=os.environ.get("TMPDIR"),
    ) as temporary:
        server = make_server(temporary, port=0)
        thread = Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        thread.start()
        host, port = server.server_address
        base_url = f"http://{host}:{port}"
        try:
            created = _json_request(
                base_url,
                "POST",
                "/api/architecture-decisions",
                payload,
                expected=201,
            )
            record = created.get("decision") if isinstance(created, dict) else None
            record_id = record.get("id") if isinstance(record, dict) else None
            if not isinstance(record_id, str) or not record_id:
                raise RuntimeError("创建决策记录后没有收到记录编号")

            response = _json_request(
                base_url,
                "GET",
                f"/api/architecture-decisions/{record_id}",
            )
            decision = response.get("decision") if isinstance(response, dict) else None
            dimensions = _validate_decision(decision, record_id)
            _verify_share_page(base_url, record_id, decision, dimensions)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    print(
        "决策分享 HTTP 冒烟检查通过：真实 POST、详情页复制链接、决策 API 和分享页内容均已核验。"
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(f"架构决策分享冒烟检查失败：{error}") from None
