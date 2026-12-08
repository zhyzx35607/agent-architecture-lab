"""验证名单循环的真实画布服务、表单、持久化和逐项结果。"""

from http.client import HTTPConnection
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_architecture_lab.workflow_canvas import load_workflow, run_workflow
from workflow_studio import make_server

WORKFLOW_FILE = ROOT / "examples" / "list_iteration" / "name-receipts.yaml"
WORKFLOW_NAME = "名单回执"
FORM_NAME = "canvas-" + WORKFLOW_NAME
NAMES = ["林澄", "周可", "陈晓"]


def _request(port, method, path, payload=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _json_request(port, method, path, payload=None, expected=200):
    status, body = _request(port, method, path, payload)
    if status != expected:
        detail = body.decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{detail}")
    return json.loads(body) if body else None


def _start_server(project):
    server = make_server(project, 0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, server.server_address[1]


def _stop_server(server, thread):
    server.shutdown()
    thread.join(timeout=5)
    server.server_close()


def _wait_for_run(port, run_id):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        run = _json_request(port, "GET", f"/api/canvas/runs/{run_id}")
        if run.get("status") == "complete":
            return run
        if run.get("status") == "error":
            raise RuntimeError(f"名单循环运行失败：{run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError("名单循环运行超时")


def _check_results(run, expected_names):
    results = (run.get("outputs") or {}).get("names_loop")
    if not isinstance(results, list):
        raise RuntimeError("运行详情没有保存循环结果列表")
    if [item.get("index") for item in results] != list(range(1, len(expected_names) + 1)):
        raise RuntimeError("名单循环没有保留原始输入序号")
    if [item.get("input") for item in results] != expected_names:
        raise RuntimeError("名单循环没有按原顺序处理输入")
    if [item.get("status") for item in results] != ["complete"] * len(expected_names):
        raise RuntimeError("名单循环没有将所有输入标记为完成")
    expected_outputs = [f"第 {index} 项：{name}，已收到登记信息。"
                        for index, name in enumerate(expected_names, 1)]
    if [item.get("output") for item in results] != expected_outputs:
        raise RuntimeError("名单循环输出内容与姓名或序号不符")
    item_events = [event for event in run.get("events", [])
                   if event.get("type") == "list_iteration_item" and event.get("status") == "complete"]
    if [event.get("input") for event in item_events] != expected_names:
        raise RuntimeError("运行事件没有按序记录每项实际输入")


def _check_empty_list(workflow):
    outputs = run_workflow(workflow, {"names": "\n  \n"}, workspace_root=ROOT)
    if outputs.get("names_loop") != []:
        raise RuntimeError("空名单没有生成空结果")


def main():
    workflow = load_workflow(WORKFLOW_FILE)
    _check_empty_list(workflow)
    with TemporaryDirectory(prefix=".list-iteration-smoke-", dir=ROOT) as temporary:
        project = Path(temporary)
        server, thread, port = _start_server(project)
        try:
            status, page = _request(port, "GET", "/canvas")
            if (status != 200 or b'value="list_iteration"' not in page
                    or "加载名单循环示例".encode() not in page
                    or "原始序号".encode() not in page or "无待处理项".encode() not in page):
                raise RuntimeError("真实画布没有循环节点和名单示例入口")
            sample = _json_request(port, "GET", "/api/canvas/list-iteration-example")
            if sample.get("workflow") != workflow or sample.get("inputs", {}).get("names") != "\n".join(NAMES):
                raise RuntimeError("画布提供的名单示例与工作流或三条输入不一致")

            _json_request(port, "POST", "/api/canvas/workflows",
                          {"name": WORKFLOW_NAME, "workflow": workflow})
            names_path = "/api/canvas/workflows"
            saved_names = _json_request(port, "GET", names_path)
            if WORKFLOW_NAME not in saved_names:
                raise RuntimeError("保存后工作流列表没有显示名单回执")
        finally:
            _stop_server(server, thread)

        server, thread, port = _start_server(project)
        try:
            saved = _json_request(port, "GET", f"/api/canvas/workflows/{quote(WORKFLOW_NAME, safe='')}")
            if saved != workflow:
                raise RuntimeError("服务重启后没有恢复已保存的画布配置")
            form = _json_request(port, "GET", f"/api/workflow-forms/{quote(FORM_NAME, safe='')}")
            fields = form.get("fields", [])
            if len(fields) != 1 or fields[0].get("input") != "names" or fields[0].get("type") != "textarea":
                raise RuntimeError("名单运行表单没有保存为多行文本字段")
            expected_run_url = f"/api/canvas/workflows/{quote(WORKFLOW_NAME, safe='')}/runs"
            if form.get("run_url") != expected_run_url:
                raise RuntimeError("名单表单没有连接到画布循环运行入口")
            status, form_page = _request(port, "GET", f"/forms/{quote(FORM_NAME, safe='')}")
            if status != 200 or b'field.type === "textarea"' not in form_page:
                raise RuntimeError("名单运行表单页面没有多行文本输入")

            started = _json_request(port, "POST", form["run_url"],
                                    {"inputs": {"names": "\n".join(NAMES)}}, expected=201)
            run = _wait_for_run(port, started["run_id"])
            _check_results(run, NAMES)
            status, detail_page = _request(port, "GET", started["result_url"])
            if status != 200 or b"/api/canvas/runs/" not in detail_page:
                raise RuntimeError("名单循环运行详情页面未显示执行数据入口")

            empty_started = _json_request(port, "POST", "/api/canvas/runs",
                                          {"workflow": saved, "inputs": {"names": []}}, expected=202)
            empty_run = _wait_for_run(port, empty_started["id"])
            empty_events = [event for event in empty_run.get("events", [])
                            if event.get("step") == "names_loop" and event.get("status") == "complete"]
            if ((empty_run.get("outputs") or {}).get("names_loop") != [] or not empty_events
                    or empty_events[-1].get("iterations") != []
                    or empty_events[-1].get("message") != "无待处理项"):
                raise RuntimeError("空列表运行详情没有显示无待处理项")
        finally:
            _stop_server(server, thread)
    print("名单循环真实服务冒烟检查通过：示例、保存重开、多行表单、三项顺序结果和空列表均正常。")


if __name__ == "__main__":
    main()
