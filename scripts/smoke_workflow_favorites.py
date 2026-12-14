"""通过真实 CLI 启动服务，验证工作流收藏、执行和重启恢复。"""

import json
from http.client import HTTPConnection
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from time import sleep

ROOT = Path(__file__).resolve().parents[1]

WORKFLOW_NAME = "offline-ticket-triage"
FAVORITE = {"kind": "workflow", "name": WORKFLOW_NAME}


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


def _start_server(directory):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(directory),
         "--port", str(port)],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Workflow Studio 服务在启动完成前退出")
            try:
                status, _ = _request(port, "GET", "/")
                if status == 200:
                    return process, port
            except OSError:
                pass
            sleep(0.05)
        raise RuntimeError("Workflow Studio 服务未能启动")
    except Exception:
        _stop_server(process)
        raise


def _stop_server(process):
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _json_response(port, method, path, payload=None):
    status, body = _request(port, method, path, payload)
    if status != 200:
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}")
    return json.loads(body)


def main():
    fixture = ROOT / "workflows" / f"{WORKFLOW_NAME}.yaml"
    if not fixture.is_file():
        raise SystemExit(f"未找到离线示例工作流：{fixture}")

    with TemporaryDirectory(prefix="workflow-favorites-smoke-", dir=gettempdir()) as temporary:
        project = Path(temporary)
        workflows = project / "workflows"
        workflows.mkdir()
        (workflows / fixture.name).write_bytes(fixture.read_bytes())

        process, port = _start_server(project)
        try:
            status, page = _request(port, "GET", "/")
            page_text = page.decode("utf-8")
            homepage_features = (
                'id="workflow-favorites"',
                'id="favorite-selected"',
                'id="favorite-current"',
                "首页收藏",
                "打开工作流配置，或直接启动运行。",
                'open.textContent = "打开配置"',
                'run.textContent = "直接运行"',
                'window.workflowFavoritesReady = openFavoriteFromUrl',
                'byId("run").click()',
            )
            if status != 200 or any(feature not in page_text for feature in homepage_features):
                raise RuntimeError("首页未提供工作流收藏入口")

            status, canvas_page = _request(port, "GET", "/canvas")
            canvas_text = canvas_page.decode("utf-8")
            canvas_features = (
                'id="favoriteSelectedCanvasWorkflow"',
                'id="favoriteCurrentCanvasWorkflow"',
                'const favoriteName=new URLSearchParams(window.location.search).get("workflow")',
                'document.getElementById("runWorkflow").click()',
            )
            if status != 200 or any(feature not in canvas_text for feature in canvas_features):
                raise RuntimeError("画布工作流列表或详情未提供收藏入口")

            workflows_list = _json_response(port, "GET", "/api/workflows")
            if WORKFLOW_NAME not in workflows_list:
                raise RuntimeError("工作流列表未载入离线示例")

            if _json_response(port, "GET", "/api/workflow-favorites") != []:
                raise RuntimeError("临时项目的初始收藏列表应为空")
            favorites = _json_response(port, "POST", "/api/workflow-favorites", {
                **FAVORITE, "favorite": True,
            })
            if favorites != [FAVORITE]:
                raise RuntimeError(f"收藏操作返回了意外列表：{favorites}")
            if _json_response(port, "GET", "/api/workflow-favorites") != [FAVORITE]:
                raise RuntimeError("收藏 GET 未返回刚保存的工作流")
            favorites = _json_response(port, "POST", "/api/workflow-favorites", {
                **FAVORITE, "favorite": False,
            })
            if favorites != [] or _json_response(port, "GET", "/api/workflow-favorites") != []:
                raise RuntimeError("取消收藏后仍保留了工作流")
            favorites = _json_response(port, "POST", "/api/workflow-favorites", {
                **FAVORITE, "favorite": True,
            })
            if favorites != [FAVORITE]:
                raise RuntimeError(f"重新收藏操作返回了意外列表：{favorites}")

            workflow = _json_response(port, "GET", f"/api/workflows/{WORKFLOW_NAME}")
            if workflow.get("name") != "Offline support ticket triage":
                raise RuntimeError("收藏工作流配置未能打开")

            status, run_body = _request(port, "POST", "/api/run", {
                "workflow": workflow,
                "inputs": {"ticket": "URGENT invoice was charged twice"},
            })
            if status != 200:
                raise RuntimeError(f"工作流运行返回 HTTP {status}：{run_body.decode('utf-8', errors='replace')}")
            events = [json.loads(line) for line in run_body.decode("utf-8").splitlines()]
            output_events = [event for event in events if event.get("step") == "triage_ticket"
                             and event.get("status") == "complete"]
            if not events or events[-1].get("status") != "finished":
                raise RuntimeError(f"工作流未正常完成：{events}")
            if not output_events or json.loads(output_events[-1]["output"]) != {
                "category": "billing", "priority": "high",
            }:
                raise RuntimeError(f"离线示例输出不符合预期：{output_events}")

            persisted_path = project / ".workflow-studio" / "workflow-favorites.json"
            if json.loads(persisted_path.read_text(encoding="utf-8")) != [FAVORITE]:
                raise RuntimeError("收藏 JSON 文件内容不正确")
        finally:
            _stop_server(process)

        process, port = _start_server(project)
        try:
            if _json_response(port, "GET", "/api/workflow-favorites") != [FAVORITE]:
                raise RuntimeError("服务重启后未恢复收藏")
        finally:
            _stop_server(process)

    print("工作流收藏冒烟验证通过：已完成列表读取、收藏与取消收藏、配置打开、实际运行和重启恢复。")


if __name__ == "__main__":
    main()
