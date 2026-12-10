"""通过真实 Workflow Studio 服务和 Chromium 检查运行备注用户流程。"""

import json
from http.client import HTTPConnection
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "agent_architecture_lab" / "workflow_canvas" / "browser_run_notes_smoke.mjs"
sys.path.insert(0, str(ROOT))

from workflow_studio import make_server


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


def _json(url, method, path, payload=None, expected=200):
    status, body = _request(url, method, path, payload)
    if status != expected:
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}")
    return json.loads(body) if body else None


def _start_run(url, workflow, inputs, expected_status):
    started = _json(url, "POST", "/api/canvas/runs", {"workflow": workflow, "inputs": inputs}, expected=202)
    run_id = started.get("id", started.get("run_id"))
    if not run_id:
        raise RuntimeError("启动工作流后没有返回运行编号")
    deadline = monotonic() + 20
    while monotonic() < deadline:
        run = _json(url, "GET", f"/api/canvas/runs/{run_id}")
        if run.get("status") == expected_status:
            return run_id
        if run.get("status") in {"error", "rejected"} and expected_status != "error":
            raise RuntimeError(f"工作流运行失败：{run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError(f"运行 {run_id} 未进入 {expected_status} 状态")


def main():
    if not SCRIPT.is_file():
        raise SystemExit(f"找不到浏览器烟测脚本：{SCRIPT}")

    verify_root = ROOT / ".verify-temp"
    verify_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="run-notes-browser-", dir=verify_root) as temporary:
        workspace = Path(temporary)
        (workspace / "is-a-directory").mkdir()
        workflow = {
            "name": "运行备注浏览器烟测",
            "nodes": [
                {"id": "prepare_result", "type": "output", "template": "上游结果：{{message}}"},
                {"id": "write_result", "type": "file_write", "path": "{{target}}", "template": "{{prepare_result}}"},
            ],
            "edges": [{"from": "prepare_result", "to": "write_result", "input": "source"}],
        }
        server = make_server(workspace, port=0)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        host, port = server.server_address
        url = f"http://{host}:{port}"
        try:
            first_id = _start_run(url, workflow, {"message": "第一条成功结果", "target": "first-result.md"}, "complete")
            second_id = _start_run(url, workflow, {"message": "第二条成功结果", "target": "second-result.md"}, "complete")
            failed_id = _start_run(url, workflow, {"message": "失败后保留的上游结果", "target": "is-a-directory"}, "error")

            browser_env = os.environ.copy()
            browser_env.pop("OPENAI_API_KEY", None)
            subprocess.run(
                ["node", str(SCRIPT), url, first_id, second_id, failed_id],
                cwd=ROOT, env=browser_env, check=True,
            )
            retry_file = workspace / "retry-result.md"
            if retry_file.read_text(encoding="utf-8") != "上游结果：失败后保留的上游结果":
                raise RuntimeError("浏览器失败步骤重跑没有写入预期文件")
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
    try:
        verify_root.rmdir()
    except OSError:
        pass
    print("真实浏览器运行备注冒烟检查通过：星标和中文备注持久化、历史筛选摘要、运行对比及失败步骤重跑跳转均可用。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"运行备注浏览器冒烟检查失败：{error}") from None
