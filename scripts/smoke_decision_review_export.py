#!/usr/bin/env python3
"""使用真实 Workflow Studio 服务验证决策评审跟进和 Markdown 导出。"""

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
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
ARCHITECTURE_IDS = ("01-stategraph-agent", "02-agent-handoff-runtime")
DIMENSIONS = ("components", "flow")
CONCLUSION = "本次评审优先选择交接边界更清晰、流程更容易审计的方案。"
RATIONALE = "迁移期间需要保留明确的状态移交路径和旧版回滚能力。"
FOLLOW_UP = {
    "reviewers": "平台组、运行时组",
    "risk": "迁移期间需保持旧版回滚能力。",
    "owner": "架构负责人",
    "due_date": "2030-01-15",
    "completed": True,
}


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
    deadline = monotonic() + 15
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
                return process, match.group(0).rstrip("/.,)")
        raise RuntimeError("Workflow Studio 未在 15 秒内输出服务地址：" + "".join(output))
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


def _request(
    base_url: str, method: str, path: str, payload: object | None = None
) -> tuple[int, dict[str, str], bytes]:
    body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    headers = {"Content-Type": "application/json"} if body is not None else {}
    request = Request(base_url + path, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers.items()), response.read()
    except HTTPError as error:
        return error.code, dict(error.headers.items()), error.read()


def _json_request(
    base_url: str,
    method: str,
    path: str,
    payload: object | None = None,
    *,
    expected_status: int,
) -> dict:
    status, _, body = _request(base_url, method, path, payload)
    if status != expected_status:
        detail = body.decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{detail}")
    try:
        result = json.loads(body)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{method} {path} 未返回有效 JSON：{error}") from None
    if not isinstance(result, dict):
        raise RuntimeError(f"{method} {path} 返回的 JSON 不是对象")
    return result


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _create_decision(base_url: str) -> dict:
    payload = {
        "first": ARCHITECTURE_IDS[0],
        "second": ARCHITECTURE_IDS[1],
        "selected": ARCHITECTURE_IDS[1],
        "dimensions": list(DIMENSIONS),
        "conclusion": CONCLUSION,
        "rationale": RATIONALE,
    }
    result = _json_request(
        base_url,
        "POST",
        "/api/architecture-decisions",
        payload,
        expected_status=201,
    )
    decision = result.get("decision")
    _require(isinstance(decision, dict), "创建响应没有返回架构决策记录")
    record_id = decision.get("id")
    _require(isinstance(record_id, str) and record_id, "创建响应没有返回决策记录编号")
    _require(
        (decision.get("first", {}).get("id"), decision.get("second", {}).get("id"))
        == ARCHITECTURE_IDS,
        "创建响应没有保留两个比较方案",
    )
    _require(
        decision.get("selected_id") == ARCHITECTURE_IDS[1],
        "创建响应没有保留所选方案",
    )
    dimensions = decision.get("dimensions")
    _require(isinstance(dimensions, list), "创建响应没有返回比较维度")
    _require(
        {row.get("key") for row in dimensions if isinstance(row, dict)} == set(DIMENSIONS)
        and len(dimensions) == len(DIMENSIONS),
        "创建响应没有保留所选比较维度",
    )
    _require(decision.get("conclusion") == CONCLUSION, "创建响应没有保留决策结论")
    _require(decision.get("rationale") == RATIONALE, "创建响应没有保留补充理由")
    _require(
        decision.get("follow_up")
        == {
            "reviewers": "",
            "risk": "",
            "owner": "",
            "due_date": "",
            "completed": False,
        },
        "新建决策的评审跟进默认值不正确",
    )
    return decision


def _save_follow_up(base_url: str, record_id: str) -> dict:
    result = _json_request(
        base_url,
        "PUT",
        f"/api/architecture-decisions/{record_id}/follow-up",
        FOLLOW_UP,
        expected_status=200,
    )
    decision = result.get("decision")
    _require(isinstance(decision, dict), "跟进更新响应没有返回架构决策记录")
    _require(decision.get("id") == record_id, "跟进更新响应的决策编号不一致")
    _require(decision.get("follow_up") == FOLLOW_UP, "跟进更新响应没有保留完整字段")
    return decision


def _verify_detail(base_url: str, created: dict, updated: dict) -> None:
    record_id = created["id"]
    result = _json_request(
        base_url,
        "GET",
        f"/api/architecture-decisions/{record_id}",
        expected_status=200,
    )
    detail = result.get("decision")
    _require(isinstance(detail, dict), "详情 API 没有返回架构决策记录")
    _require(detail.get("id") == record_id, "详情 API 返回的决策编号不一致")
    _require(detail.get("follow_up") == FOLLOW_UP, "详情 API 没有保存评审跟进")
    for field in ("first", "second", "selected_id", "dimensions", "conclusion", "rationale"):
        _require(detail.get(field) == updated.get(field), f"详情 API 没有保留字段：{field}")


def _nested_text(value: object) -> list[str]:
    if isinstance(value, dict):
        return [text for item in value.values() for text in _nested_text(item)]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _nested_text(item)]
    if value is None or value == "":
        return []
    return [str(value)]


def _validate_markdown(markdown: str, decision: dict) -> None:
    first = decision["first"]
    second = decision["second"]
    selected = first if decision["selected_id"] == first["id"] else second
    expected = [
        "# 架构决策记录",
        f"- 方案一：{first['name']}（`{first['id']}`）",
        f"- 方案二：{second['name']}（`{second['id']}`）",
        f"- 所选方案：{selected['name']}（`{selected['id']}`）",
        "- 日期：",
        "## 维度比较",
        "## 结论",
        decision["conclusion"],
        "## 补充理由",
        decision["rationale"],
    ]
    dimensions = decision.get("dimensions", [])
    for row in dimensions:
        expected.extend(
            [
                f"### {row['label']}",
                f"**{first['name']}**",
                f"**{second['name']}**",
            ]
        )
        expected.extend(_nested_text(row.get("first")))
        expected.extend(_nested_text(row.get("second")))
    for item in expected:
        _require(item in markdown, f"Markdown 导出缺少内容：{item}")


def _download_markdown(base_url: str, decision: dict) -> str:
    record_id = decision["id"]
    status, headers, body = _request(
        base_url, "GET", f"/api/architecture-decisions/{record_id}/markdown"
    )
    _require(status == 200, f"Markdown 导出返回 HTTP {status}")
    content_type = next(
        (value for key, value in headers.items() if key.lower() == "content-type"), ""
    )
    content_disposition = next(
        (value for key, value in headers.items() if key.lower() == "content-disposition"),
        "",
    )
    _require("text/markdown" in content_type.lower(), "Markdown 导出的 Content-Type 不正确")
    _require("attachment" in content_disposition.lower(), "Markdown 导出没有附件响应头")
    try:
        markdown = body.decode("utf-8")
    except UnicodeDecodeError as error:
        raise RuntimeError(f"Markdown 导出不是有效 UTF-8：{error}") from None
    _validate_markdown(markdown, decision)
    return markdown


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
            candidates = sorted(root.glob(pattern), reverse=True)
            for candidate in candidates:
                if candidate.is_file():
                    return candidate
    return None


def _verify_browser_download(base_url: str, decision: dict, temporary: Path) -> None:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("未安装 Playwright，跳过 Chromium 下载核验。")
        return

    executable = _find_chromium()
    try:
        with sync_playwright() as playwright:
            launch_options = {"headless": True}
            if executable is not None:
                launch_options["executable_path"] = str(executable)
            try:
                browser = playwright.chromium.launch(**launch_options)
            except PlaywrightError as error:
                print(f"未找到可启动的 Chromium，跳过浏览器下载核验：{error}")
                return
            try:
                page = browser.new_page(accept_downloads=True)
                browser_errors: list[str] = []
                page.on(
                    "console",
                    lambda message: browser_errors.append(f"console.error: {message.text}")
                    if message.type == "error"
                    else None,
                )
                page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
                page.on(
                    "response",
                    lambda response: browser_errors.append(
                        f"HTTP {response.status}: {response.url}"
                    )
                    if response.status >= 500
                    else None,
                )
                response = page.goto(
                    f"{base_url}/architecture-decisions/{decision['id']}",
                    wait_until="domcontentloaded",
                )
                _require(
                    response is not None and response.status == 200,
                    "Chromium 打开决策详情页失败",
                )
                download_link = page.locator(
                    f'a[href="/api/architecture-decisions/{decision["id"]}/markdown"]'
                )
                if download_link.count() == 0:
                    download_link = page.get_by_role("link", name="下载 Markdown 记录")
                download_link.wait_for(state="visible", timeout=10000)
                with page.expect_download() as download_info:
                    download_link.click()
                download_path = temporary / "browser-architecture-decision.md"
                download_info.value.save_as(download_path)
                _validate_markdown(download_path.read_text(encoding="utf-8"), decision)
                _require(not browser_errors, "浏览器错误：" + "; ".join(browser_errors))
            finally:
                browser.close()
    except PlaywrightError as error:
        raise RuntimeError(f"Chromium 决策详情下载核验失败：{error}") from None
    print("真实 Chromium 已打开决策详情页并下载 Markdown；浏览器错误为零。")


def main() -> None:
    with TemporaryDirectory(
        prefix="architecture-decision-review-export-smoke-",
        dir=os.environ.get("TMPDIR"),
    ) as temporary:
        process, base_url = _start_server(Path(temporary))
        print(f"真实 Workflow Studio CLI 服务已启动：{base_url}（临时数据目录）")
        try:
            created = _create_decision(base_url)
            print(f"已通过真实 HTTP 创建决策记录：{created['id']}")
            updated = _save_follow_up(base_url, created["id"])
            _verify_detail(base_url, created, updated)
            print("已通过真实 HTTP 保存并读取完整评审跟进字段。")
            markdown = _download_markdown(base_url, updated)
            print(f"Markdown HTTP 导出核验通过（{len(markdown)} 字符）。")
            _verify_browser_download(base_url, updated, Path(temporary))
        finally:
            _stop_server(process)
            print("Workflow Studio CLI 服务已停止。")
    print("架构决策评审跟进与 Markdown 导出冒烟检查通过。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"架构决策评审导出冒烟检查失败：{error}") from None
