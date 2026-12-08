"""通过真实 Workflow Studio HTTP 服务核对节点时间线和运行记录下载。"""

import json
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
import os
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
NODE_ORDER = ["prepare_ticket", "classify_ticket", "route_ticket", "review_triage", "triage_result"]
TICKET = "请紧急核查客户的账单重复扣款，并说明处理方案。"


def _request(url, method="GET", path="/", payload=None):
    parsed = urlsplit(url)
    connection = HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def _free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _stop_server(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _start_server(directory):
    port = _free_port()
    url = f"http://127.0.0.1:{port}/"
    environment = os.environ.copy()
    environment.pop("OPENAI_API_KEY", None)
    process = subprocess.Popen(
        [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(directory), "--port", str(port)],
        cwd=ROOT, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Workflow Studio 服务未能启动")
            try:
                status, _, _ = _request(url)
                if status == 200:
                    return process, url
            except OSError:
                pass
            sleep(0.05)
        raise RuntimeError("Workflow Studio 服务启动超时")
    except Exception:
        _stop_server(process)
        raise


def _json_request(url, method, path, payload=None, expected=200):
    status, _, body = _request(url, method, path, payload)
    if status != expected:
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}")
    return json.loads(body) if body else None


def _wait_for_run(url, run_id):
    deadline = monotonic() + 20
    while monotonic() < deadline:
        run = _json_request(url, "GET", f"/api/canvas/runs/{run_id}")
        if run.get("status") == "complete":
            return run
        if run.get("status") in {"error", "rejected"}:
            raise RuntimeError(f"工作流运行失败：{run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError("工作流运行超时")


def _timestamp(value):
    if not isinstance(value, str):
        raise RuntimeError("节点事件缺少时间戳")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _check_timeline(run, inputs):
    events = run.get("events", [])
    node_events = [event for event in events if event.get("step") in NODE_ORDER]
    if [event.get("step") for event in node_events if event.get("status") == "complete"] != NODE_ORDER:
        raise RuntimeError("节点完成事件没有按工作流顺序记录")
    completed = {}
    starts = {}
    for event in node_events:
        step = event["step"]
        if event.get("status") == "running":
            starts[step] = event
            continue
        if event.get("status") != "complete":
            raise RuntimeError(f"节点 {step} 没有成功完成")
        start = starts.get(step)
        if not start or event.get("started_at") != start.get("started_at"):
            raise RuntimeError(f"节点 {step} 缺少匹配的开始事件")
        if start.get("inputs") != event.get("inputs") or not isinstance(event.get("inputs"), dict):
            raise RuntimeError(f"节点 {step} 的输入没有保存在完整时间线中")
        if not isinstance(event.get("duration_ms"), (int, float)) or event["duration_ms"] < 0:
            raise RuntimeError(f"节点 {step} 缺少有效耗时")
        if _timestamp(event["ended_at"]) < _timestamp(event["started_at"]):
            raise RuntimeError(f"节点 {step} 的结束时间早于开始时间")
        if "output" not in event or run.get("outputs", {}).get(step) != event["output"]:
            raise RuntimeError(f"节点 {step} 的输出与运行结果不一致")
        completed[step] = event

    if len(starts) != len(NODE_ORDER) or set(completed) != set(NODE_ORDER):
        raise RuntimeError("运行记录没有包含全部五个节点的开始和完成事件")
    if completed[NODE_ORDER[0]]["inputs"].get("ticket") != inputs["ticket"]:
        raise RuntimeError("首个节点的输入没有保留工作流原始内容")
    for previous, current, field in zip(NODE_ORDER, NODE_ORDER[1:], ("text", "triage", "triage", "review")):
        if completed[current]["inputs"].get(field) != completed[previous]["output"]:
            raise RuntimeError(f"节点 {current} 没有记录来自 {previous} 的输入")

    chronological = [_timestamp(completed[step]["started_at"]) for step in NODE_ORDER]
    if chronological != sorted(chronological):
        raise RuntimeError("节点开始时间没有按执行顺序递增")


def main():
    with TemporaryDirectory(prefix=".execution-timeline-smoke-", dir=ROOT) as temporary:
        process, url = _start_server(Path(temporary))
        try:
            workflow = _json_request(url, "GET", "/api/canvas/example")
            if [node.get("id") for node in workflow.get("nodes", [])] != NODE_ORDER:
                raise RuntimeError("Workflow Studio 的离线示例不再是预期的五节点工作流")
            inputs = {"ticket": TICKET}
            started = _json_request(url, "POST", "/api/canvas/runs", {
                "workflow": workflow, "inputs": inputs,
            }, expected=202)
            run_id = started.get("id", started.get("run_id"))
            if not run_id:
                raise RuntimeError("启动运行后没有返回运行编号")
            run = _wait_for_run(url, run_id)
            _check_timeline(run, inputs)

            status, headers, body = _request(url, path=f"/api/canvas/runs/{run_id}/download")
            if status != 200:
                raise RuntimeError(f"下载运行记录返回 HTTP {status}：{body.decode('utf-8', errors='replace')}")
            disposition = headers.get("Content-Disposition", "")
            if "attachment" not in disposition.lower() or run_id not in disposition:
                raise RuntimeError("下载响应没有提供带运行编号的附件文件名")
            exported = json.loads(body)
            if exported.get("id") != run_id or exported.get("status") != "complete":
                raise RuntimeError("下载的 JSON 没有包含完整运行标识和终态")
            if exported.get("events") != run["events"] or exported.get("outputs") != run["outputs"]:
                raise RuntimeError("下载的运行记录没有保留完整节点事件和输出")
            if exported.get("inputs") != inputs or exported.get("workflowDefinition") != workflow:
                raise RuntimeError("下载的运行记录没有保留原始输入和工作流定义")
            print("节点时间线 HTTP 冒烟检查通过：五个节点的顺序、输入、输出、状态、时间与耗时，以及完整 JSON 下载均正常。")
        finally:
            _stop_server(process)


if __name__ == "__main__":
    main()
