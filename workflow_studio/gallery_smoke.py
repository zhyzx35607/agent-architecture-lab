"""通过真实 Studio 服务验证模板浏览、保存副本、运行和结果查看。"""

import http.client
import json
import socket
import subprocess
import sys
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


def _request(url, method="GET", path="/", payload=None):
    parsed = urlsplit(url)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    try:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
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


def _run_starter_workflow(url):
    status, page = _request(url)
    if status != 200 or b'/canvas#starters' not in page:
        raise RuntimeError("Studio 首页未提供工作流模板入口")

    status, page = _request(url, path="/canvas")
    if status != 200 or any(control not in page for control in
                            (b'id="openStarters"', b'id="starterPreview"', b'id="createStarter"')):
        raise RuntimeError("工作流画布缺少模板浏览、预览或创建控件")

    status, body = _request(url, path="/api/workflow-starters")
    if status != 200:
        raise RuntimeError("无法读取工作流模板库")
    gallery = json.loads(body)
    entry = next((item for item in gallery if item.get("id") == "support-ticket-triage"), None)
    if entry is None:
        raise RuntimeError("模板库缺少支持工单分类模板")
    if not all(entry.get(key) for key in ("purpose", "preview", "required_inputs", "input_examples")):
        raise RuntimeError("模板缺少用途、预览或输入示例")

    workflow_name = "工单分类冒烟副本"
    route = f"/api/workflow-starters/{quote(entry['id'], safe='')}/workflows"
    status, body = _request(url, "POST", route, {"name": workflow_name})
    if status not in (200, 201):
        raise RuntimeError(f"无法从模板创建已保存的画布副本：HTTP {status} {body.decode(errors='replace')}")
    created = json.loads(body)
    workflow = created.get("workflow")
    if created.get("name") != workflow_name or not isinstance(workflow, dict):
        raise RuntimeError("模板创建接口未返回命名后的可编辑副本")
    if workflow.get("nodes") != entry["workflow"].get("nodes") or workflow.get("edges") != entry["workflow"].get("edges"):
        raise RuntimeError("创建的工作流副本没有保留模板节点和连接")
    status, body = _request(url, path="/api/canvas/workflows")
    if status != 200 or workflow_name not in json.loads(body):
        raise RuntimeError("从模板创建的副本没有立即保存到画布工作流列表")

    summary = next(node for node in workflow["nodes"] if node["id"] == "handoff_summary")
    summary["template"] += "\n处理说明：副本已编辑"
    status, _ = _request(url, "POST", "/api/canvas/workflows",
                         {"name": workflow["name"], "workflow": workflow})
    if status != 200:
        raise RuntimeError("无法保存模板的可编辑副本")
    status, body = _request(url, path=f"/api/canvas/workflows/{quote(workflow_name, safe='')}")
    if status != 200 or json.loads(body) != workflow:
        raise RuntimeError("保存后的工作流未保留副本修改")

    inputs = entry["input_examples"]
    status, body = _request(url, "POST", "/api/canvas/runs", {"workflow": workflow, "inputs": inputs})
    if status != 202:
        raise RuntimeError("模板副本未能启动真实执行器")
    run_id = json.loads(body)["run_id"]
    for _ in range(100):
        status, body = _request(url, path=f"/api/canvas/runs/{run_id}")
        if status != 200:
            raise RuntimeError("无法读取模板副本的运行结果")
        run = json.loads(body)
        if run["status"] not in ("queued", "running"):
            break
        sleep(0.05)
    else:
        raise RuntimeError("模板副本运行超时")
    if run["status"] != "complete":
        raise RuntimeError(f"模板副本运行失败：{run.get('error') or run['status']}")
    triage = run["outputs"]["classify_ticket"]
    if triage.get("category") != "technical" or triage.get("priority") != "high":
        raise RuntimeError("真实执行器未按输入示例生成正确的工单分类和优先级")
    result = run["outputs"]["handoff_summary"]
    if not all(text in result for text in ("技术支持", "高", "副本已编辑")):
        raise RuntimeError("运行摘要未包含分类结果和副本修改")
    if run["workflow"] != workflow or run["inputs"] != inputs:
        raise RuntimeError("运行详情未保留工作流副本和实际输入")

    status, page = _request(url, path=run["detail_url"])
    if status != 200 or "工作流运行详情".encode() not in page or run_id.encode() not in page:
        raise RuntimeError("无法打开模板副本的运行详情页")


def _run_browser_workflow(url):
    script = ROOT / "workflow_studio" / "gallery_browser_smoke.mjs"
    temporary_root = ROOT / ".tmp"
    environment = os.environ.copy()
    environment["TMPDIR"] = str(temporary_root)
    environment.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(temporary_root / "ms-playwright"))
    try:
        completed = subprocess.run(
            ["node", str(script), url], cwd=ROOT, check=True, capture_output=True,
            text=True, timeout=90, env=environment,
        )
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "浏览器 UI 冒烟验证失败").strip()
        raise RuntimeError(detail) from None
    print(completed.stdout.strip())


def main():
    temporary_root = ROOT / ".tmp"
    temporary_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="workflow-gallery-", dir=temporary_root) as temporary:
        project = Path(temporary)
        port = _free_port()
        url = f"http://127.0.0.1:{port}/"
        server = subprocess.Popen(
            [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(project),
             "--port", str(port)],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("Studio 服务在画布可用前退出")
                try:
                    status, page = _request(url, path="/canvas")
                    if status == 200 and "工作流画布".encode() in page:
                        break
                except OSError:
                    pass
                sleep(0.05)
            else:
                raise RuntimeError("Studio 服务未能打开工作流画布")
            _run_starter_workflow(url)
            _run_browser_workflow(url)
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
    print("工作流模板浏览、编辑副本、真实执行与结果查看冒烟验证通过。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"工作流模板冒烟验证失败：{error}") from None
