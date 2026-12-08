"""验证人工编辑节点的真实运行、保存恢复与可选浏览器交互。"""

import argparse
import json
import os
from http.client import HTTPConnection
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_NAME = "human-edit-notification"
SOURCE_NODE = "draft_notice"
EDIT_NODE = "edit_notice"
WRITER_NODE = "write_notice"
SOURCE_DATE = "2026年12月12日"
TARGET_DATE = "2027年1月15日"


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix=None):
        return super()._format_usage(usage, actions, groups,
                                     prefix="用法：" if prefix is None else prefix)


def _request(url, method="GET", path="/", payload=None):
    parsed = urlsplit(url)
    connection = HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _start_server(directory):
    port = _free_port()
    url = f"http://127.0.0.1:{port}/"
    environment = os.environ.copy()
    environment.pop("OPENAI_API_KEY", None)
    process = subprocess.Popen(
        [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(directory),
         "--port", str(port)],
        cwd=ROOT, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Workflow Studio 服务未能启动")
            try:
                status, _ = _request(url)
                if status == 200:
                    return process, url
            except OSError:
                pass
            sleep(0.05)
        raise RuntimeError("Workflow Studio 服务启动超时")
    except Exception:
        _stop_server(process)
        raise


def _stop_server(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _json_request(url, method, path, payload=None, expected=200):
    status, body = _request(url, method, path, payload)
    if status != expected:
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}")
    return json.loads(body) if body else None


def _example(url):
    result = _json_request(url, "GET", "/api/canvas/human-edit-example")
    workflow = result.get("workflow", result)
    inputs = result.get("inputs", {"date": SOURCE_DATE})
    if not isinstance(workflow, dict) or not isinstance(inputs, dict):
        raise RuntimeError("人工编辑示例没有返回工作流和输入")
    if not any(node.get("type") == "human_edit" for node in workflow.get("nodes", [])):
        raise RuntimeError("示例没有人工编辑节点")
    return workflow, inputs


def _save_and_reopen(url, workflow):
    _json_request(url, "POST", "/api/canvas/workflows", {
        "name": WORKFLOW_NAME, "workflow": workflow,
    })
    restored = _json_request(url, "GET", f"/api/canvas/workflows/{WORKFLOW_NAME}")
    if restored != workflow:
        raise RuntimeError("保存后重新打开的人工编辑工作流与原配置不一致")
    return restored


def _writer_path(workflow):
    writer = next((node for node in workflow["nodes"] if node.get("id") == WRITER_NODE), None)
    if not writer or not isinstance(writer.get("path"), str):
        raise RuntimeError(f"工作流缺少写入节点 {WRITER_NODE}")
    return writer["path"]


def _wait_for_run(url, run_id, target):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        run = _json_request(url, "GET", f"/api/canvas/runs/{run_id}")
        if run.get("status") == target:
            return run
        if run.get("status") in {"error", "rejected"}:
            raise RuntimeError(f"运行在到达 {target} 前结束：{run.get('status')} {run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError(f"运行未能在限定时间内到达 {target}")


def _edit_content(original, target_date):
    if not isinstance(original, str):
        raise RuntimeError("待编辑通知正文不是文本")
    import re
    updated, count = re.subn(r"20\d{2}年\d{1,2}月\d{1,2}日", target_date, original, count=1)
    if count != 1:
        raise RuntimeError("通知草稿中没有可修改的日期")
    return updated


def _assert_source_ran_once(run):
    events = [event for event in run.get("events", []) if event.get("step") == SOURCE_NODE]
    completed = [event for event in events if event.get("status") == "complete"]
    started = [event for event in events if event.get("status") == "running"]
    if len(completed) != 1 or len(started) != 1:
        raise RuntimeError(f"上游草稿节点执行次数不为 1：running={len(started)}, complete={len(completed)}")


def _run_http_smoke(url, root, workflow, inputs, target_date):
    restored = _save_and_reopen(url, workflow)
    writer_path = root / _writer_path(restored)
    writer_path.unlink(missing_ok=True)
    started = _json_request(url, "POST", "/api/canvas/runs", {
        "workflow": restored, "inputs": inputs,
    }, expected=202)
    run_id = started.get("id", started.get("run_id"))
    if not run_id:
        raise RuntimeError("启动工作流后没有返回运行编号")
    pending = _wait_for_run(url, run_id, "pending_human_edit")
    _assert_source_ran_once(pending)
    if writer_path.exists():
        raise RuntimeError("人工编辑提交前，下游通知文件已经生成")
    edit = pending.get("pending_human_edit") or {}
    original_fields = edit.get("fields", {})
    original = original_fields.get("content")
    if not isinstance(original, str) or SOURCE_DATE not in original:
        raise RuntimeError("待编辑内容没有保留原始通知日期")
    submitted = _edit_content(original, target_date)
    _json_request(url, "POST", f"/api/canvas/runs/{run_id}/decision", {
        "action": "continue", "fields": {"content": submitted},
    }, expected=202)
    complete = _wait_for_run(url, run_id, "complete")
    _assert_source_ran_once(complete)
    if not writer_path.is_file():
        raise RuntimeError("继续执行后没有生成下游通知文件")
    actual = writer_path.read_text(encoding="utf-8")
    if target_date not in actual or actual != submitted:
        raise RuntimeError("下游通知文件没有采用人工提交的真实内容")
    event = next((item for item in complete.get("events", [])
                  if item.get("step") == EDIT_NODE and item.get("status") == "complete"), None)
    if not event or event.get("original_output") != original_fields or event.get("edited_output") != {"content": submitted}:
        raise RuntimeError("人工编辑完成事件未保留原始内容与提交内容供对照")
    decision = complete.get("decision", {})
    if (decision.get("action") != "continue"
            or decision.get("original_fields") != original_fields
            or decision.get("fields") != {"content": submitted}):
        raise RuntimeError("运行记录没有同时保留人工编辑前后的内容")
    detail = _json_request(url, "GET", f"/api/canvas/runs/{run_id}")
    page_status, page = _request(url, "GET", f"/runs/{run_id}")
    if page_status != 200 or "原始内容" not in page.decode("utf-8") or "提交内容" not in page.decode("utf-8"):
        raise RuntimeError("真实运行详情页没有提供原始内容和提交内容对照")
    return run_id, detail


def _run_browser_smoke(url, root, workflow, inputs, target_date):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "浏览器冒烟需要可选依赖 Playwright；先执行 `python -m pip install playwright`，"
            "再执行 `python -m playwright install chromium`。HTTP 端到端检查无需此依赖。"
        ) from error

    writer_path = root / _writer_path(workflow)
    writer_path.unlink(missing_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(url + "canvas", wait_until="domcontentloaded")
        page.locator("#loadHumanEditSample").click()
        page.locator("#notice").get_by_text("已加载免模型密钥通知示例。", exact=False).wait_for(timeout=10000)
        page.locator("#workflowName").fill(WORKFLOW_NAME)
        page.locator("#rootInputs").fill(json.dumps(inputs, ensure_ascii=False, indent=2))
        page.locator("#saveCanvasWorkflow").click()
        page.get_by_text(f"已保存工作流“{WORKFLOW_NAME}”。").wait_for(timeout=10000)
        page.locator("#savedCanvasWorkflows").select_option(WORKFLOW_NAME)
        page.locator("#openSavedCanvasWorkflow").click()
        page.get_by_text(f"已打开工作流“{WORKFLOW_NAME}”，可继续编辑或运行。").wait_for(timeout=10000)
        reopened_edit_node = page.locator('.node.kind-human_edit[data-id="edit_notice"]')
        if reopened_edit_node.count() != 1:
            raise RuntimeError("从画布重新打开后，人工编辑节点没有保留")
        page.locator("#runWorkflow").click()
        page.locator("#approvalPanel").wait_for(state="visible", timeout=15000)
        records = _json_request(url, "GET", "/api/canvas/runs")
        run_id = next((record.get("id") for record in records
                       if record.get("workflow") == WORKFLOW_NAME
                       and record.get("status") == "pending_human_edit"), None)
        if not run_id:
            raise RuntimeError("浏览器运行没有到达待人工编辑状态")
        pending = _json_request(url, "GET", f"/api/canvas/runs/{run_id}")
        _assert_source_ran_once(pending)
        if writer_path.exists():
            raise RuntimeError("浏览器操作中，继续之前下游文件已经生成")
        with page.expect_popup() as popup:
            page.get_by_role("link", name="查看运行详情页").click()
        detail_page = popup.value
        detail_page.wait_for_load_state("domcontentloaded")
        detail_page.locator("#field-content").wait_for(timeout=10000)
        original = (pending.get("pending_human_edit") or {}).get("fields", {}).get("content")
        if not isinstance(original, str):
            raise RuntimeError("浏览器运行详情没有可编辑正文")
        if detail_page.locator("#field-content").input_value() != original:
            raise RuntimeError("浏览器暂停时，待编辑框没有显示原始草稿")
        submitted = _edit_content(original, target_date)
        detail_page.locator("#field-content").fill(submitted)
        detail_page.get_by_role("button", name="继续执行").click()
        detail_page.wait_for_function(
            "() => document.querySelector('#status')?.textContent.includes('已完成')", timeout=15000,
        )
        complete = _wait_for_run(url, run_id, "complete")
        _assert_source_ran_once(complete)
        if not writer_path.is_file() or writer_path.read_text(encoding="utf-8") != submitted:
            raise RuntimeError("浏览器修改日期并继续后，下游文件没有写入修改内容")
        edit_section = detail_page.locator("#content section").filter(
            has=detail_page.get_by_role("heading", name="edit_notice · 已完成"),
        )
        comparison = edit_section.locator("pre")
        if comparison.count() != 2:
            raise RuntimeError("浏览器运行详情没有并排展示原始与提交内容")
        original_display = json.loads(comparison.nth(0).inner_text())
        submitted_display = json.loads(comparison.nth(1).inner_text())
        if original_display != {"content": original} or submitted_display != {"content": submitted}:
            raise RuntimeError("浏览器运行详情中的原始或提交正文与实际值不一致")
        browser.close()
    return run_id


def main():
    parser = argparse.ArgumentParser(
        description="验证工作流人工编辑节点的真实运行和浏览器操作",
        formatter_class=ChineseHelpFormatter,
    )
    parser._optionals.title = "选项"
    parser.add_argument("--browser", action="store_true", help="额外使用 Playwright 操作真实画布和运行详情页")
    parser.add_argument("--date", default=TARGET_DATE, metavar="日期",
                        help="提交到下游文件的通知日期（默认：2027年1月15日）")
    for action in parser._actions:
        if action.option_strings == ["-h", "--help"]:
            action.help = "显示帮助信息并退出"
    args = parser.parse_args()
    if not args.date.strip():
        parser.error("--date 不能为空")
    state_root = ROOT / ".verify-temp"
    state_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="human-edit-step-", dir=state_root) as temporary:
        project = Path(temporary)
        process, url = _start_server(project)
        try:
            workflow, inputs = _example(url)
            run_id, detail = _run_http_smoke(url, project, workflow, inputs, args.date)
            browser_run_id = None
            if args.browser:
                browser_run_id = _run_browser_smoke(url, project, workflow, inputs, args.date)
        finally:
            _stop_server(process)
    suffix = "，Playwright 浏览器操作通过" if args.browser else ""
    browser_run = f"；浏览器运行 {browser_run_id}" if browser_run_id else ""
    print(f"人工编辑端到端冒烟检查通过：保存重开（画布仍有人工编辑节点）、{SOURCE_NODE} 仅执行一次、继续前无下游文件、日期写入与运行详情原始/提交对照均通过（HTTP 运行 {run_id}{browser_run}）{suffix}。")


if __name__ == "__main__":
    main()
