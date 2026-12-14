#!/usr/bin/env python3
"""使用真实 CLI 服务和已有 Chromium 验证架构决策跟进事项。"""

from datetime import date, timedelta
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
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
FIELDS = {
    "reviewers": "评审人（每行一位）",
    "risk": "风险",
    "owner": "负责人",
    "due_date": "截止日期",
}
FILTERS = {"待跟进": "pending", "已完成": "completed", "已逾期": "overdue"}


def _json_request(base_url, path):
    with urlopen(base_url + path, timeout=10) as response:
        assert response.status == 200, f"GET {path}: HTTP {response.status}"
        return json.load(response)


def _start_server(directory):
    process = subprocess.Popen(
        [sys.executable, "-m", "workflow_studio", "serve",
         "--directory", str(directory), "--port", "0"],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", bufsize=1,
    )
    output_queue = Queue()

    def read_output():
        for line in process.stdout:
            output_queue.put(line)
        output_queue.put(None)

    Thread(target=read_output, daemon=True).start()
    deadline = monotonic() + 15
    output = []
    try:
        while monotonic() < deadline:
            try:
                line = output_queue.get(timeout=0.1)
            except Empty:
                if process.poll() is not None:
                    break
                continue
            if line is None:
                break
            output.append(line)
            match = re.search(r"https?://[^\s]+", line)
            if match:
                return process, match.group(0).rstrip("/.,)")
        raise RuntimeError("Workflow Studio 未在 15 秒内启动：" + "".join(output))
    except BaseException:
        _stop_server(process)
        raise


def _stop_server(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _find_chromium():
    roots = [Path.home() / ".cache" / "ms-playwright",
             Path.home() / "Library" / "Caches" / "ms-playwright"]
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured and configured != "0":
        roots.insert(0, Path(configured).expanduser())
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
        for candidate in sorted(
            {path for pattern in patterns for path in root.glob(pattern)}, reverse=True
        ):
            if candidate.is_file():
                return candidate
    configured_binary = Path(os.environ.get("CHROME_BIN", "")).expanduser()
    if configured_binary.is_file():
        return configured_binary
    raise RuntimeError("未找到已有 Chromium；请设置 PLAYWRIGHT_BROWSERS_PATH 或 CHROME_BIN。不会下载浏览器。")


def _verify_browser(base_url):
    from playwright.sync_api import expect, sync_playwright

    browser_errors = []
    decisions = []

    def save_and_check(record_id, follow_up, label):
        page.get_by_role("button", name=re.compile(r"^(新增|编辑)评审跟进$")).click()
        form = page.locator("form.follow-up-form")
        expect(form).to_be_visible()
        for name, field_label in FIELDS.items():
            form.get_by_label(field_label, exact=True).fill(follow_up[name])
        form.get_by_label("已完成", exact=True).set_checked(follow_up["completed"])
        with page.expect_response(
            f"{base_url}/api/architecture-decisions/{record_id}/follow-up"
        ) as saved:
            form.get_by_role("button", name="保存跟进", exact=True).click()
        assert saved.value.status == 200, saved.value.text()
        record = saved.value.json()["decision"]
        assert record["id"] == record_id
        assert record["follow_up"] == follow_up
        expected = [follow_up[name] or "暂无资料" for name in FIELDS] + [label]
        facts = page.locator(".follow-up-facts:visible dd")
        expect(facts).to_have_text(expected)
        assert page.reload(wait_until="domcontentloaded").status == 200
        expect(facts).to_have_text(expected)
        page.get_by_role("button", name="编辑评审跟进", exact=True).click()
        expect(form).to_be_visible()
        for name, field_label in FIELDS.items():
            expect(form.get_by_label(field_label, exact=True)).to_have_value(follow_up[name])
        expect(form.get_by_label("已完成", exact=True)).to_be_checked(checked=follow_up["completed"])
        form.get_by_role("button", name="取消", exact=True).click()
        expect(form).not_to_be_visible()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=str(_find_chromium()))
        try:
            page = browser.new_page()
            page.on("console", lambda message: browser_errors.append(f"console.error: {message.text}")
                    if message.type == "error" else None)
            page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
            page.on("response", lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}")
                    if 500 <= response.status < 600 else None)
            today = date(*page.evaluate(
                "(() => { const now = new Date(); return [now.getFullYear(), now.getMonth() + 1, now.getDate()]; })()"
            ))
            yesterday = (today - timedelta(days=1)).isoformat()
            for index, label in enumerate(FILTERS, start=1):
                assert page.goto(f"{base_url}/architecture-compare").status == 200
                page.locator("#first").select_option("01-stategraph-agent")
                page.locator("#second").select_option("02-agent-handoff-runtime")
                page.get_by_role("button", name="比较方案", exact=True).click()
                expect(page.locator("#results-section")).to_be_visible()
                for checkbox in page.locator(".decision-dimension").all():
                    checkbox.set_checked(checkbox.get_attribute("value") in {"components", "flow"})
                page.locator("#selected-architecture").select_option("02-agent-handoff-runtime")
                conclusion = f"跟进冒烟决策：{label}—{index}"
                page.get_by_label("决策结论", exact=True).fill(conclusion)
                page.get_by_label("补充理由（可选）", exact=True).fill(f"真实跟进事项端到端检查第 {index} 条。")
                with page.expect_response(f"{base_url}/api/architecture-decisions") as created:
                    page.get_by_role("button", name="保存决策记录", exact=True).click()
                assert created.value.status == 201, created.value.text()
                record = created.value.json()["decision"]
                assert record["conclusion"] == conclusion
                assert record["selected_id"] == "02-agent-handoff-runtime"
                assert {item["key"] for item in record["dimensions"]} == {"components", "flow"}
                page.get_by_role("link", name="查看决策详情", exact=True).click()
                follow_up = {
                    "reviewers": f"{label}评审甲\n{label}评审乙",
                    "risk": f"{label}风险\n需要确认的影响范围",
                    "owner": f"{label}负责人",
                    "due_date": today.isoformat() if label == "待跟进" else yesterday,
                    "completed": label == "已完成",
                }
                initial = dict(follow_up)
                if label == "待跟进":
                    initial["due_date"] = ""
                elif label == "已完成":
                    initial.update(risk="初始风险，尚未完成评审", completed=False)
                save_and_check(record["id"], initial, "待跟进" if label == "待跟进" else "已逾期")
                if initial != follow_up:
                    save_and_check(record["id"], follow_up, label)
                decisions.append((record["id"], follow_up))
                print(f"浏览器已创建并保存「{label}」决策，刷新显示和重新编辑的全部字段一致。")

            assert page.goto(f"{base_url}/architecture-decisions").status == 200
            expect(page.locator(".decision-card:visible")).to_have_count(3)
            assert page.reload(wait_until="domcontentloaded").status == 200
            expect(page.locator(".decision-card:visible")).to_have_count(3)
            for index, (label, value) in enumerate(FILTERS.items(), start=1):
                page.locator("#follow-up-filter").select_option(value)
                cards = page.locator(".decision-card:visible")
                expect(cards).to_have_count(1)
                expect(cards.get_by_text(f"跟进冒烟决策：{label}—{index}", exact=True)).to_be_visible()
                expect(cards.get_by_text(label, exact=True)).to_be_visible()
                expect(cards.get_by_text("已逾期", exact=True)).to_have_count(int(label == "已逾期"))
        finally:
            browser.close()
    assert not browser_errors, "浏览器错误：" + "; ".join(browser_errors)
    print("三类筛选及逾期标签通过；无截止日期与当天待跟进、过期但已完成的边界通过。")
    print("浏览器错误为零：console.error=0，pageerror=0，HTTP 5xx=0。")
    return decisions


def main():
    with TemporaryDirectory(
        prefix="df-", dir=os.environ.get("TMPDIR")
    ) as temporary:
        process, base_url = _start_server(Path(temporary))
        print(f"真实 Workflow Studio CLI 服务已启动：{base_url}（临时数据目录位于 TMPDIR）")
        try:
            decisions = _verify_browser(base_url)
        finally:
            _stop_server(process)
        process, restarted_url = _start_server(Path(temporary))
        try:
            listed = _json_request(restarted_url, "/api/architecture-decisions")["decisions"]
            assert len(listed) == 3
            by_id = {record["id"]: record for record in listed}
            for record_id, follow_up in decisions:
                assert by_id[record_id]["follow_up"] == follow_up, record_id
                detail = _json_request(restarted_url, f"/api/architecture-decisions/{record_id}")["decision"]
                assert detail["id"] == record_id
                assert detail["follow_up"] == follow_up, record_id
        finally:
            _stop_server(process)
    print("架构决策跟进事项端到端冒烟检查通过：浏览器创建、保存编辑、刷新筛选和重启持久化均已核验。")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(f"架构决策跟进事项冒烟检查失败：{error}") from None
