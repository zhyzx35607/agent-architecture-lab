"""Exercise workflow starter browsing, copying, execution, and result viewing."""

import json
from http.client import HTTPConnection
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import quote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
STARTER_ID = "support-ticket-triage"


def _request(base_url, method, path, payload=None):
    parsed = urlsplit(base_url)
    connection = HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _json_request(base_url, method, path, payload=None, expected=200):
    status, body = _request(base_url, method, path, payload)
    if status != expected:
        detail = body.decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{detail}")
    return json.loads(body) if body else None


def _free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _start_server(directory):
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(directory),
         "--port", str(port)],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Workflow Studio 服务未能启动")
            try:
                status, _ = _request(base_url, "GET", "/canvas")
                if status == 200:
                    return process, base_url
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


def _wait_for_run(base_url, run_id):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        run = _json_request(base_url, "GET", f"/api/canvas/runs/{run_id}")
        if run.get("status") == "complete":
            return run
        if run.get("status") == "error":
            raise RuntimeError(f"模板工作流运行失败：{run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError("模板工作流运行超时")


def main():
    with TemporaryDirectory(prefix=".workflow-starters-smoke-", dir=ROOT) as temporary:
        process, base_url = _start_server(Path(temporary))
        try:
            status, page = _request(base_url, "GET", "/canvas")
            page_text = page.decode("utf-8")
            if status != 200 or any(marker not in page_text for marker in (
                'id="starterList"', 'id="starterPreview"', "创建可编辑副本", "/api/canvas/starters",
            )):
                raise RuntimeError("真实工作流画布没有模板浏览、预览和创建入口")

            starters = _json_request(base_url, "GET", "/api/canvas/starters")
            starter = next((item for item in starters if item.get("id") == STARTER_ID), None)
            if not starter or not starter.get("description") or not starter.get("inputs"):
                raise RuntimeError("工单模板缺少说明或输入示例")
            graph = starter.get("workflow")
            if not isinstance(graph, dict) or not graph.get("nodes"):
                raise RuntimeError("工单模板没有可预览的画布节点")

            copy_name = f"{starter['title']}_副本"
            editable_copy = json.loads(json.dumps(graph, ensure_ascii=False))
            editable_copy["name"] = copy_name
            output_node = next((node for node in editable_copy["nodes"] if node.get("id") == "triage_result"), None)
            if output_node is None:
                raise RuntimeError("工单模板缺少预期结果节点")
            output_node["label"] = "烟测编辑后的工单结果"
            saved = _json_request(base_url, "POST", "/api/canvas/workflows", {
                "name": copy_name,
                "workflow": editable_copy,
            })
            if saved.get("name") != copy_name:
                raise RuntimeError("画布没有保存模板副本")
            reopened = _json_request(
                base_url, "GET", f"/api/canvas/workflows/{quote(copy_name, safe='')}"
            )
            reopened_output = next(node for node in reopened["nodes"] if node.get("id") == "triage_result")
            if reopened.get("name") != copy_name or reopened_output.get("label") != "烟测编辑后的工单结果":
                raise RuntimeError("保存的模板副本无法重新打开或保留编辑内容")

            started = _json_request(base_url, "POST", "/api/canvas/runs", {
                "workflow": reopened,
                "inputs": starter["inputs"],
            }, expected=202)
            run_id = started.get("id", started.get("run_id"))
            if not run_id:
                raise RuntimeError("画布启动运行后没有返回运行编号")
            run = _wait_for_run(base_url, run_id)
            result = run.get("outputs", {}).get("triage_result", "")
            if "工单分流建议" not in result or "优先级：high" not in result or "紧急队列" not in result:
                raise RuntimeError(f"工作流结果不符合预期：{result}")

            status, detail_page = _request(base_url, "GET", f"/runs/{run_id}")
            detail_text = detail_page.decode("utf-8")
            if status != 200 or "工作流运行详情" not in detail_text or f"/api/canvas/runs/${{runId}}" not in detail_text:
                raise RuntimeError("运行结果页面没有连接到画布运行详情")
            viewed_run = _json_request(base_url, "GET", f"/api/canvas/runs/{run_id}")
            if viewed_run.get("status") != "complete" or viewed_run.get("outputs", {}).get("triage_result") != result:
                raise RuntimeError("运行详情接口没有返回已完成的模板结果")

            print("工作流模板真实入口冒烟检查通过：模板浏览与预览、编辑副本保存重开、真实执行和结果详情均正常。")
        finally:
            _stop_server(process)


if __name__ == "__main__":
    main()
