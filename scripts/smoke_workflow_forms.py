"""用真实 Workflow Studio 服务检查运行表单的执行、结果和持久化。"""

import json
import socket
import subprocess
import sys
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

ROOT = Path(__file__).resolve().parents[1]


def request(port, method, route, payload=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, route, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def require_json(port, method, route, payload=None, expected=200):
    status, body = request(port, method, route, payload)
    if status != expected:
        raise RuntimeError(f"{method} {route} 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}")
    return json.loads(body)


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_for_run(port, run_id):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        run = require_json(port, "GET", f"/api/runs/{run_id}")
        if run.get("status") not in {"running", "queued"}:
            if run.get("status") not in {"complete", "completed", "finished"}:
                raise RuntimeError(f"工作流运行失败：{run.get('error', run.get('status'))}")
            return run
        sleep(0.05)
    raise RuntimeError("工作流运行超时")


def start_server(port, project):
    return subprocess.Popen(
        [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(project),
         "--port", str(port)],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def wait_for_server(process, port):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Workflow Studio 服务在启动完成前退出")
        try:
            status, body = request(port, "GET", "/")
            if status == 200 and b"Workflow Studio" in body:
                return
        except OSError:
            pass
        sleep(0.05)
    raise RuntimeError("Workflow Studio 服务未能启动")


def stop_server(process):
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def smoke(project, port):
    status, page = request(port, "GET", "/")
    if status != 200 or b"Workflow Studio" not in page:
        raise RuntimeError("Workflow Studio 编辑器未能打开")

    example = require_json(port, "GET", "/api/workflow-forms/example")
    name = example["name"]
    workflow = example["workflow"]
    fields = example["fields"]
    if {field["type"] for field in fields} != {"text", "number", "select"}:
        raise RuntimeError("文本整理示例没有覆盖文本、数字和单选字段")
    for field in fields:
        if field["input"] == "title":
            field["default"] = "默认标题"
        elif field["input"] == "version":
            field["default"] = 1
        elif field["input"] == "method":
            field["default"] = field["options"][0]
    require_json(port, "POST", "/api/workflows", {"name": name, "workflow": workflow})
    require_json(port, "POST", f"/api/workflow-forms/{name}", {"fields": fields})

    status, form_page = request(port, "GET", f"/forms/{name}")
    if status != 200 or b"lang=\"zh-CN\"" not in form_page or "\ufffd".encode() in form_page:
        raise RuntimeError("中文运行表单未能打开")
    saved = require_json(port, "GET", f"/api/workflow-forms/{name}")
    if saved.get("fields") != fields:
        raise RuntimeError("已保存的表单字段与示例不一致")

    inputs = {"title": "季度回顾", "version": 2, "method": "段落整理"}
    started = require_json(port, "POST", f"/api/workflow-forms/{name}/runs",
                           {"inputs": inputs}, expected=201)
    run = wait_for_run(port, started["run_id"])
    if run.get("inputs") != inputs:
        raise RuntimeError(f"工作流收到的输入不正确：{run.get('inputs')}")
    result_path = project / ".agent-lab" / "workflow_forms" / "text-organizer-result.md"
    sample_path = project / ".agent-lab" / "workflow_forms" / "examples" / "段落整理"
    if not result_path.is_file() or not sample_path.is_file():
        raise RuntimeError("运行没有生成结果文件或所选的本地文本素材")
    result_text = result_path.read_text(encoding="utf-8")
    sample_text = sample_path.read_text(encoding="utf-8")
    if not all(value in result_text for value in ("季度回顾", "2", "段落整理", sample_text)):
        raise RuntimeError("实际工作流输出没有包含填写值和所选文本素材")
    if result_text not in (run.get("outputs", {}) or {}).values():
        raise RuntimeError("运行记录中的最终输出与实际结果文件不符")
    status, result_page = request(port, "GET", started["result_url"])
    if status != 200 or "季度回顾".encode() not in result_page:
        raise RuntimeError("真实运行结果页未展示本次输出")

    invalid = require_json(port, "POST", f"/api/workflow-forms/{name}/runs",
                           {"inputs": {**inputs, "version": "两"}}, expected=400)
    if not invalid.get("error"):
        raise RuntimeError("表单未拒绝无效数字输入")
    invalid = require_json(port, "POST", f"/api/workflow-forms/{name}/runs",
                           {"inputs": {**inputs, "method": "未知方式"}}, expected=400)
    if not invalid.get("error"):
        raise RuntimeError("表单未拒绝不在选项中的单选值")

    old_workflow = {
        "name": "旧入口示例",
        "steps": [{"id": "write_result", "type": "write_markdown", "path": "旧入口结果.md",
                   "content": "未配置表单的工作流继续正常运行。"}],
    }
    response_status, response_body = request(
        port, "POST", "/api/run", {"workflow": old_workflow, "inputs": {}}
    )
    events = [json.loads(line) for line in response_body.decode("utf-8").splitlines()]
    if response_status != 200 or events[-1].get("status") != "finished":
        raise RuntimeError("未配置表单的旧工作流运行入口异常")
    if (project / "旧入口结果.md").read_text(encoding="utf-8") != old_workflow["steps"][0]["content"]:
        raise RuntimeError("旧工作流没有写出真实运行结果")

    return fields


def main():
    temporary_root = ROOT / ".verify-temp"
    temporary_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="workflow-forms-", dir=temporary_root) as temporary:
        project = Path(temporary)
        port = free_port()
        server = start_server(port, project)
        try:
            wait_for_server(server, port)
            fields = smoke(project, port)
        finally:
            stop_server(server)

        server = start_server(port, project)
        try:
            wait_for_server(server, port)
            saved = require_json(port, "GET", "/api/workflow-forms/text-organizer")
            if saved.get("fields") != fields:
                raise RuntimeError("重启后表单字段或默认值未能恢复")
            defaults = {field["input"]: field["default"] for field in fields if "default" in field}
            if set(defaults) != {"title", "version", "method"}:
                raise RuntimeError("重启后表单默认值未能恢复")
            started = require_json(port, "POST", "/api/workflow-forms/text-organizer/runs",
                                   {"inputs": {}}, expected=201)
            default_run = wait_for_run(port, started["run_id"])
            if default_run.get("inputs") != defaults:
                raise RuntimeError("重启后的运行表单没有应用已保存的默认值")
        finally:
            stop_server(server)
    try:
        temporary_root.rmdir()
    except OSError:
        pass
    print("Workflow Studio 真实表单执行、结果页、重启持久化和旧入口冒烟检查通过。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"Workflow 表单冒烟检查失败：{error}") from None
