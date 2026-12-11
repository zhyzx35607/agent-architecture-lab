"""用真实 Workflow Studio HTTP 服务验证从失败节点重跑。"""

import json
from http.client import HTTPConnection
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
FAILED_STEP = "write_result"
FOLLOW_UP_STEP = "follow_up"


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
        [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(directory), "--port", str(port)],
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
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _json(url, method, path, payload=None, expected=200):
    status, body = _request(url, method, path, payload)
    if status != expected:
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}")
    return json.loads(body) if body else None


def _wait_for_run(url, run_id, expected_status):
    deadline = monotonic() + 20
    while monotonic() < deadline:
        run = _json(url, "GET", f"/api/canvas/runs/{run_id}")
        if run.get("status") == expected_status:
            return run
        if run.get("status") in {"error", "rejected"} and expected_status != "error":
            raise RuntimeError(f"重跑失败：{run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError(f"运行 {run_id} 未进入 {expected_status} 状态")


def main():
    workflow = {
        "name": "失败步骤重跑冒烟工作流",
        "nodes": [
            {"id": "prepare_result", "type": "output", "template": "已复用的上游结果：{{message}}"},
            {"id": FAILED_STEP, "type": "file_write", "path": "{{target}}", "template": "{{prepare_result}}"},
            {"id": FOLLOW_UP_STEP, "type": "output", "template": "后续结果：{{write_result}}"},
        ],
        "edges": [
            {"from": "prepare_result", "to": FAILED_STEP, "input": "source"},
            {"from": FAILED_STEP, "to": FOLLOW_UP_STEP, "input": "result"},
        ],
    }
    with TemporaryDirectory(prefix=".workflow-retry-smoke-", dir=ROOT) as temporary:
        workspace = Path(temporary)
        escaped_file = workspace.parent / f"{workspace.name}-escape.md"
        inputs = {"message": "retry smoke", "target": f"../{escaped_file.name}"}
        process, url = _start_server(workspace)
        try:
            started = _json(url, "POST", "/api/canvas/runs", {
                "workflow": workflow, "inputs": inputs,
            }, expected=202)
            original_id = started.get("id", started.get("run_id"))
            if not original_id:
                raise RuntimeError("启动失败用例后没有返回运行编号")
            failed = _wait_for_run(url, original_id, "error")
            if not any(event.get("step") == FAILED_STEP and event.get("status") == "error"
                       for event in failed.get("events", [])):
                raise RuntimeError("原运行没有记录目标节点的真实失败事件")
            detail_status, detail_page = _request(url, "GET", f"/runs/{original_id}")
            if detail_status != 200 or any(label.encode("utf-8") not in detail_page for label in (
                "从失败步骤重新运行", "沿用原运行参数", "后续步骤", "步骤输入（JSON）", "retryInputs",
            )):
                raise RuntimeError("失败运行详情页没有说明参数沿用和后续步骤，或缺少步骤重跑入口")
            if failed.get("outputs", {}).get("prepare_result") != "已复用的上游结果：retry smoke":
                raise RuntimeError("失败记录没有保存上游节点输出")

            failed_event = next(event for event in reversed(failed["events"])
                                if event.get("step") == FAILED_STEP and event.get("status") == "error")
            original_failure_inputs = json.loads(json.dumps(failed_event.get("inputs", {}), ensure_ascii=False))
            original_failure_output = {
                "output": failed_event.get("output"),
                "error": failed_event.get("error"),
            }
            original_outputs = json.loads(json.dumps(failed.get("outputs", {}), ensure_ascii=False))
            adjusted_inputs = dict(failed_event.get("inputs", {}))
            adjusted_inputs["target"] = "retry-result.md"
            retried = _json(url, "POST", f"/api/canvas/runs/{original_id}/retry", {
                "step": FAILED_STEP, "inputs": adjusted_inputs,
            }, expected=202)
            retry_id = retried.get("run_id")
            if not retry_id or retry_id == original_id:
                raise RuntimeError("重跑没有创建独立的运行编号")
            completed = _wait_for_run(url, retry_id, "complete")
            retry_detail_status, retry_detail_page = _request(url, "GET", f"/runs/{retry_id}")
            if retry_detail_status != 200 or any(label.encode("utf-8") not in retry_detail_page for label in (
                "重试步骤：", "查看原失败运行", "data.retryStep", "data.retryOf",
                "/runs/${encodeURIComponent(data.retryOf)}",
            )):
                raise RuntimeError("重试详情页没有展示重试步骤并提供返回原失败运行的链接")

            if completed.get("retryOf") != original_id or completed.get("retryStep") != FAILED_STEP:
                raise RuntimeError("新运行记录没有关联原运行和重跑节点")
            if completed.get("inputs") != inputs:
                raise RuntimeError("新运行没有沿用原运行参数")
            completed_steps = [event["step"] for event in completed.get("events", [])
                               if event.get("status") == "complete" and not event.get("reused")]
            if completed_steps != [FAILED_STEP, FOLLOW_UP_STEP]:
                raise RuntimeError(f"重跑应执行失败节点和后续节点，实际完成节点：{completed_steps}")
            expected_output = "已复用的上游结果：retry smoke"
            if completed.get("outputs", {}).get("prepare_result") != expected_output:
                raise RuntimeError("新运行没有沿用失败前已完成的上游输出")
            if completed.get("outputs", {}).get(FAILED_STEP) != expected_output:
                raise RuntimeError("失败节点重跑结果不正确")
            expected_follow_up = f"后续结果：{expected_output}"
            if completed.get("outputs", {}).get(FOLLOW_UP_STEP) != expected_follow_up:
                raise RuntimeError("重跑没有将修复后的结果交给后续步骤")
            output_file = workspace / "retry-result.md"
            if not output_file.is_file() or output_file.read_text(encoding="utf-8") != expected_output:
                raise RuntimeError("重跑没有写入调整后的目标文件")

            original_after = _json(url, "GET", f"/api/canvas/runs/{original_id}")
            retry_after = _json(url, "GET", f"/api/canvas/runs/{retry_id}")
            if original_after.get("status") != "error":
                raise RuntimeError("重试改变了原失败记录的状态")
            if original_after.get("outputs", {}) != original_outputs:
                raise RuntimeError("重试改变了原失败记录的步骤输出")
            unchanged_failure = next((event for event in reversed(original_after.get("events", []))
                                      if event.get("step") == FAILED_STEP and event.get("status") == "error"), None)
            if unchanged_failure is None or unchanged_failure.get("inputs", {}) != original_failure_inputs:
                raise RuntimeError("重试改变了原失败步骤的输入")
            if {key: unchanged_failure.get(key) for key in original_failure_output} != original_failure_output:
                raise RuntimeError("重试改变了原失败步骤的输出或错误信息")
            if retry_after.get("status") != "complete" or retry_after.get("outputs", {}).get(FOLLOW_UP_STEP) != expected_follow_up:
                raise RuntimeError("新重试记录无法读取后续步骤结果")

            history = _json(url, "GET", "/api/canvas/runs")
            if not {original_id, retry_id}.issubset({record.get("id") for record in history}):
                raise RuntimeError("原运行和重跑记录未同时出现在运行历史中")
            print(f"失败步骤重跑 HTTP 冒烟检查通过：{original_id} → {retry_id}；原失败记录保持不变，上游输出已沿用，失败步骤和后续步骤均已完成。")
        finally:
            _stop_server(process)
            escaped_file.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"工作流失败步骤重跑冒烟检查失败：{error}") from None
