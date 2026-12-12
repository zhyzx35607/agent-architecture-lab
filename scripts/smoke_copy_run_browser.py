"""通过真实 Workflow Studio 服务和 Chromium 检查完整复制运行流程。"""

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
SCRIPT = ROOT / "agent_architecture_lab" / "workflow_canvas" / "browser_copy_run_smoke.mjs"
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


def _start_run(url, workflow, inputs):
    started = _json(url, "POST", "/api/canvas/runs", {"workflow": workflow, "inputs": inputs}, expected=202)
    run_id = started.get("id", started.get("run_id"))
    if not run_id:
        raise RuntimeError("启动工作流后没有返回运行编号")
    deadline = monotonic() + 20
    while monotonic() < deadline:
        run = _json(url, "GET", f"/api/canvas/runs/{run_id}")
        if run.get("status") == "complete":
            return run_id
        if run.get("status") in {"error", "rejected"}:
            raise RuntimeError(f"工作流运行失败：{run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError(f"运行 {run_id} 未在时限内完成")


def main():
    if not SCRIPT.is_file():
        raise SystemExit(f"找不到浏览器烟测脚本：{SCRIPT}")

    with TemporaryDirectory(prefix="copy-run-browser-") as temporary:
        workspace = Path(temporary)
        workflow = {
            "name": "完整复制运行浏览器烟测",
            "nodes": [
                {"id": "result", "type": "output", "template": "Greeting: {{name}}; order={{order}}"},
            ],
            "edges": [],
        }
        inputs = {
            "name": "Original Customer",
            "order": "ORD-1001",
            "context": {"priority": "normal", "labels": ["smoke", "replay"]},
        }
        server = make_server(workspace, port=0)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        host, port = server.server_address
        url = f"http://{host}:{port}"
        try:
            source_id = _start_run(url, workflow, inputs)
            browser_env = os.environ.copy()
            browser_env.pop("OPENAI_API_KEY", None)
            subprocess.run(
                ["node", str(SCRIPT), url, source_id],
                cwd=ROOT,
                env=browser_env,
                check=True,
            )
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
    print("真实浏览器完整复制运行冒烟检查通过：编辑后的完整输入创建独立运行、输出正确且来源链接有效。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"完整复制运行浏览器冒烟检查失败：{error}") from None
