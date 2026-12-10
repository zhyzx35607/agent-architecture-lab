"""启动真实 Workflow Studio，检查条件分支导入、执行和重开。"""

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
    process = subprocess.Popen(
        [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(directory), "--port", str(port)],
        cwd=_ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}/"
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
        detail = body.decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{detail}")
    return json.loads(body) if body else None


def _wait_for_run(url, run_id):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        run = _json_request(url, "GET", f"/api/canvas/runs/{run_id}")
        if run.get("status") == "complete":
            return run
        if run.get("status") == "error":
            raise RuntimeError(f"条件分支运行失败：{run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError("条件分支运行超时")


def _run_case(url, workflow, inputs, selected, skipped, expected_text):
    started = _json_request(url, "POST", "/api/canvas/runs", {
        "workflow": workflow,
        "inputs": inputs,
    }, expected=202)
    run_id = started.get("id", started.get("run_id"))
    if not run_id:
        raise RuntimeError("画布启动运行后没有返回运行编号")
    run = _wait_for_run(url, run_id)
    events = {event["step"]: event for event in run["events"] if event.get("status") != "running"}
    comparison = events.get("amount_condition", {}).get("comparison", {})
    if events.get(selected, {}).get("status") != "complete":
        raise RuntimeError(f"所选路线 {selected} 没有产生输出")
    if events.get(skipped, {}).get("status") != "skipped":
        raise RuntimeError(f"未选择路线 {skipped} 没有标为未执行")
    if events[skipped].get("output") != "未被所选分支执行" or skipped in run.get("outputs", {}):
        raise RuntimeError(f"未选择路线 {skipped} 产生了执行输出")
    if expected_text not in events[selected].get("output", ""):
        raise RuntimeError(f"所选路线 {selected} 输出内容不正确")
    detail = _request(url, path=f"/runs/{run_id}")[1].decode("utf-8")
    if "已选择：" not in detail or "未执行（未选中分支）" not in detail:
        raise RuntimeError("运行详情没有显示条件选择结果和未执行节点")
    return comparison


def main():
    with TemporaryDirectory(prefix=".conditional-branches-smoke-", dir=_ROOT) as temporary:
        directory = Path(temporary)
        process, url = _start_server(directory)
        try:
            status, page = _request(url, path="/canvas")
            if status != 200 or b'value="condition"' not in page or "加载订单分流示例".encode() not in page:
                raise RuntimeError("真实画布没有条件节点或订单分流入口")
            sample = _json_request(url, "GET", "/api/canvas/conditional-branches-example")
            original = sample["workflow"]
            saved = _json_request(url, "POST", "/api/canvas/export", {"workflow": original})["yaml"]
            saved_path = directory / "order-routing.yaml"
            saved_path.write_text(saved, encoding="utf-8")
        finally:
            _stop_server(process)

        process, url = _start_server(directory)
        try:
            preview = _json_request(url, "POST", "/api/canvas/import", {
                "yaml": saved_path.read_text(encoding="utf-8"),
            })
            reopened = preview["workflow"]
            if reopened != original:
                raise RuntimeError("保存后重开的条件配置或连线发生变化")
            high = _run_case(
                url, reopened, {"order": {"id": "ORD-1001", "total": 1680}},
                "detailed_order", "standard_order", "1680",
            )
            low = _run_case(
                url, reopened, {"order": {"id": "ORD-1002", "total": 720}},
                "standard_order", "detailed_order", "常规订单处理",
            )
            missing = _run_case(
                url, reopened, {"order": {"id": "ORD-1003"}},
                "standard_order", "detailed_order", "常规订单处理",
            )
            if not high.get("matched") or low.get("matched") or missing.get("field_available"):
                raise RuntimeError("条件比较值或默认分支选择结果不正确")
            print("条件分支真实画布冒烟检查通过：高金额、默认路线、缺少字段、保存重开和执行详情均正常。")
        finally:
            _stop_server(process)


if __name__ == "__main__":
    main()
