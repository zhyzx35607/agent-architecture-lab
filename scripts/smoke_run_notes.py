"""用真实 Workflow Studio 服务检查运行星标、备注、历史和重跑。"""

import json
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
import sys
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


def _start_server(directory):
    server = make_server(directory, port=0)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    return server, thread, f"http://{server.server_address[0]}:{server.server_port}/"


def _stop_server(server, thread):
    server.shutdown()
    thread.join(timeout=5)
    server.server_close()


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
            raise RuntimeError(f"工作流运行失败：{run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError(f"运行 {run_id} 未进入 {expected_status} 状态")


def _start_run(url, workflow, inputs, expected_status):
    started = _json(url, "POST", "/api/canvas/runs", {"workflow": workflow, "inputs": inputs}, expected=202)
    run_id = started.get("id", started.get("run_id"))
    if not run_id:
        raise RuntimeError("启动工作流后没有返回运行编号")
    return run_id, _wait_for_run(url, run_id, expected_status)


def main():
    success_workflow = {
        "name": "运行备注冒烟工作流",
        "nodes": [{"id": "result", "type": "output", "template": "结果：{{message}}"}],
        "edges": [],
    }
    failure_workflow = {
        "name": "运行备注失败重跑冒烟工作流",
        "nodes": [
            {"id": "prepare_result", "type": "output", "template": "已复用的上游结果：{{message}}"},
            {"id": "write_result", "type": "file_write", "path": "{{target}}", "template": "{{prepare_result}}"},
        ],
        "edges": [{"from": "prepare_result", "to": "write_result", "input": "source"}],
    }
    with TemporaryDirectory(prefix=".run-notes-smoke-", dir=ROOT) as temporary:
        workspace = Path(temporary)
        (workspace / "is-a-directory").mkdir()
        server, thread, url = _start_server(workspace)
        try:
            first_id, first = _start_run(url, success_workflow, {"message": "第一个样本"}, "complete")
            second_id, second = _start_run(url, success_workflow, {"message": "第二个样本"}, "complete")
            failed_id, failed = _start_run(url, failure_workflow, {
                "message": "失败后保留的上游结果", "target": "is-a-directory",
            }, "error")
            if first.get("outputs", {}).get("result") != "结果：第一个样本" or second.get("outputs", {}).get("result") != "结果：第二个样本":
                raise RuntimeError("真实运行没有产生预期输出")
            if not any(event.get("step") == "write_result" and event.get("status") == "error"
                       for event in failed.get("events", [])):
                raise RuntimeError("失败样本没有记录 file_write 节点错误")

            _json(url, "POST", f"/api/canvas/runs/{first_id}/notes", {
                "favorite": True, "note": "这个版本效果最好，优先留作对比样本。",
            })
            _json(url, "POST", f"/api/canvas/runs/{second_id}/notes", {
                "favorite": False, "note": "这里出现工具调用偏差，作为普通记录保留。",
            })
            _json(url, "POST", f"/api/canvas/runs/{failed_id}/notes", {
                "favorite": True, "note": "失败样本：确认重跑入口可用。",
            })
        finally:
            _stop_server(server, thread)

        server, thread, url = _start_server(workspace)
        try:
            runs = _json(url, "GET", "/api/canvas/runs")
            by_id = {run["id"]: run for run in runs}
            if not {first_id, second_id, failed_id}.issubset(by_id):
                raise RuntimeError("重启后运行历史缺少已保存的样本")
            if (by_id[first_id].get("favorite") is not True
                    or by_id[first_id].get("note") != "这个版本效果最好，优先留作对比样本。"
                    or by_id[second_id].get("favorite") is not False
                    or by_id[second_id].get("note") != "这里出现工具调用偏差，作为普通记录保留。"):
                raise RuntimeError("重启后星标或中文备注没有恢复")
            starred = [run for run in runs if run.get("favorite")]
            if {run["id"] for run in starred} != {first_id, failed_id}:
                raise RuntimeError("历史星标筛选数据没有准确排除未星标记录")
            if not all(run.get("detail_url") == f"/runs/{run['id']}" for run in starred):
                raise RuntimeError("星标历史记录没有指向现有运行详情入口")

            canvas = _request(url, path="/canvas")[1].decode("utf-8")
            if not all(fragment in canvas for fragment in (
                'id="starredRunsOnly"', 'className="history-note"',
                "run.favorite", "run.note", 'id="compareSelectedRuns"',
            )):
                raise RuntimeError("运行历史页面缺少星标筛选、备注摘要或对比选择控件")

            details = _request(url, path=by_id[failed_id]["detail_url"])
            if details[0] != 200 or "从失败步骤重新运行" not in details[1].decode("utf-8"):
                raise RuntimeError("失败记录无法进入包含失败步骤重跑入口的详情页")
            first_detail = _json(url, "GET", f"/api/canvas/runs/{first_id}")
            if first_detail.get("note") != "这个版本效果最好，优先留作对比样本。":
                raise RuntimeError("运行详情没有恢复已保存的备注")

            comparison_url = f"/run-compare?first={first_id}&second={second_id}"
            comparison_page = _request(url, path=comparison_url)
            if comparison_page[0] != 200 or "两次运行对比" not in comparison_page[1].decode("utf-8"):
                raise RuntimeError("运行历史的对比入口没有打开现有对比页面")
            comparison = _json(url, "GET", f"/api/run-comparison?first={first_id}&second={second_id}")
            if comparison.get("first", {}).get("id") != first_id or comparison.get("second", {}).get("id") != second_id:
                raise RuntimeError("现有对比接口没有读取这两条画布运行记录")

            failed_detail = _json(url, "GET", f"/api/canvas/runs/{failed_id}")
            failed_event = next(event for event in reversed(failed_detail["events"])
                                if event.get("step") == "write_result" and event.get("status") == "error")
            retry_inputs = dict(failed_event.get("inputs", {}))
            retry_inputs["target"] = "retry-result.md"
            retried = _json(url, "POST", f"/api/canvas/runs/{failed_id}/retry", {
                "step": "write_result", "inputs": retry_inputs,
            }, expected=202)
            retry_id = retried.get("run_id", retried.get("id"))
            if not retry_id or retry_id == failed_id:
                raise RuntimeError("失败详情没有创建独立的重跑记录")
            completed = _wait_for_run(url, retry_id, "complete")
            if completed.get("retryOf") != failed_id or completed.get("outputs", {}).get("write_result") != "已复用的上游结果：失败后保留的上游结果":
                raise RuntimeError("失败节点重跑没有沿用上游结果")
            if (workspace / "retry-result.md").read_text(encoding="utf-8") != "已复用的上游结果：失败后保留的上游结果":
                raise RuntimeError("失败步骤重跑没有写入预期文件")
            print(f"运行备注冒烟检查通过：重启恢复 {len(runs)} 条记录，星标筛选、详情/对比入口及失败重跑均可用（{first_id[:8]}、{second_id[:8]}、{failed_id[:8]}）。")
        finally:
            _stop_server(server, thread)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"运行备注冒烟检查失败：{error}") from None
