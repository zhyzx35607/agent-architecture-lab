"""验证画布人工确认、拒绝和服务重启后的恢复流程。"""

import json
from http.client import HTTPConnection
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlsplit


_ROOT = Path(__file__).resolve().parents[1]
_FINAL = "human-approval-final.md"
_DRAFT = "human-approval-draft.md"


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
    process = subprocess.Popen(
        [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(directory), "--port", str(port)],
        cwd=_ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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


def _wait_for_run(url, run_id, target):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        run = _json_request(url, "GET", f"/api/canvas/runs/{run_id}")
        if run.get("status") == target:
            return run
        if run.get("status") in {"error", "rejected"}:
            if run.get("status") != target:
                raise RuntimeError(f"运行在到达 {target} 前结束：{run.get('status')} {run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError(f"运行未能在限定时间内到达 {target}")


def _start_example(url):
    result = _json_request(url, "POST", "/api/canvas/runs", {
        "workflow": _json_request(url, "GET", "/api/canvas/human-approval-example"),
        "inputs": {},
    }, expected=202)
    return result.get("id", result.get("run_id"))


def _wait_for_approval(url):
    run_id = _start_example(url)
    if not run_id:
        raise RuntimeError("启动运行后没有返回运行编号")
    run = _wait_for_run(url, run_id, "pending_approval")
    pending = run.get("pending_approval")
    if not pending or not isinstance(pending.get("fields", {}).get("content"), str):
        raise RuntimeError("运行详情没有展示可编辑的草稿内容")
    return run_id, run


def _approve(url, run_id, content):
    _json_request(url, "POST", f"/api/canvas/runs/{run_id}/decision", {
        "action": "approve", "fields": {"content": content},
    }, expected=202)
    return _wait_for_run(url, run_id, "complete")


def _verify_editor(url):
    status, page = _request(url, "GET", "/canvas")
    text = page.decode("utf-8")
    for marker in ('id="runWorkflow"', 'id="loadApprovalSample"', "修改后批准", "拒绝执行"):
        if status != 200 or marker not in text:
            raise RuntimeError(f"工作流编辑器缺少人工确认入口：{marker}")


def main():
    with TemporaryDirectory(prefix=".workflow-human-approval-smoke-", dir=_ROOT) as temporary:
        root = Path(temporary)
        process, url = _start_server(root)
        try:
            _verify_editor(url)
            status, page = _request(url, "GET", "/api/canvas/human-approval-example")
            if status != 200 or b"approval" not in page or b"file_write" not in page:
                raise RuntimeError("人工确认文件示例未能从 Workflow Studio 加载")

            run_id, run = _wait_for_approval(url)
            if not (root / _DRAFT).is_file() or (root / _FINAL).exists():
                raise RuntimeError("审核前应写出草稿文件，且最终文件必须不存在")
            detail_status, detail = _request(url, "GET", f"/runs/{run_id}")
            if detail_status != 200 or "待人工确认" not in detail.decode("utf-8"):
                raise RuntimeError("现有运行详情页没有展示待审核内容")
            edited = run["pending_approval"]["fields"]["content"] + "\n\n人工审核补充：允许发布。"
            _approve(url, run_id, edited)
            if (root / _FINAL).read_text(encoding="utf-8") != edited:
                raise RuntimeError("最终文件没有采用审核人修改后的内容")

            (root / _FINAL).unlink()
            rejected_id, _ = _wait_for_approval(url)
            _json_request(url, "POST", f"/api/canvas/runs/{rejected_id}/decision", {"action": "reject"})
            rejected = _wait_for_run(url, rejected_id, "rejected")
            if (root / _FINAL).exists() or rejected.get("pending_approval"):
                raise RuntimeError("拒绝后仍执行了最终写入步骤")

            (root / _DRAFT).unlink()
            restarted_id, _ = _wait_for_approval(url)
        finally:
            _stop_server(process)

        process, url = _start_server(root)
        try:
            runs = _json_request(url, "GET", "/api/canvas/runs")
            restored = next((item for item in runs if item.get("id") == restarted_id), None)
            if not restored or restored.get("status") != "pending_approval":
                raise RuntimeError("服务重启后未恢复待审核运行")
            detail = _json_request(url, "GET", f"/api/canvas/runs/{restarted_id}")
            if detail.get("pending_approval", {}).get("fields", {}).get("content") != (root / _DRAFT).read_text(encoding="utf-8"):
                raise RuntimeError("服务重启后运行详情中的待审核草稿不完整")
            edited = detail["pending_approval"]["fields"]["content"] + "\n\n重启后审核：批准。"
            _approve(url, restarted_id, edited)
            if (root / _FINAL).read_text(encoding="utf-8") != edited:
                raise RuntimeError("服务重启后批准未能写出最终文件")
        finally:
            _stop_server(process)

    print("人工确认冒烟检查通过：编辑器启动、修改后批准、拒绝和重启后批准均符合预期。")


if __name__ == "__main__":
    main()
