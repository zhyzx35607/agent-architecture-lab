"""通过真实 Studio 服务验证模板浏览、保存副本、运行和结果查看。"""

from copy import deepcopy
import http.client
import json
import socket
import subprocess
import sys
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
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

    workflow = deepcopy(entry["workflow"])
    workflow["name"] = "工单分类冒烟副本"
    summary = next(node for node in workflow["nodes"] if node["id"] == "handoff_summary")
    summary["template"] += "\n处理说明：副本已编辑"
    status, _ = _request(url, "POST", "/api/canvas/workflows",
                         {"name": workflow["name"], "workflow": workflow})
    if status != 200:
        raise RuntimeError("无法保存模板的可编辑副本")
    status, body = _request(url, path=f"/api/canvas/workflows/{quote(workflow['name'], safe='')}")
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


def _run_saved_template_workflow(url):
    """Exercise reusable-template management and the real canvas executor."""
    template_name = "冒烟工单模板"
    renamed_template = "重命名冒烟工单模板"
    workflow_name = "冒烟工单副本"

    status, body = _request(url, path="/api/canvas/example")
    if status != 200:
        raise RuntimeError("无法从画布加载多节点示例工作流")
    template = json.loads(body)
    expected_nodes = {node["id"] for node in template["nodes"]}
    if len(expected_nodes) < 2 or not template.get("edges"):
        raise RuntimeError("冒烟工作流没有足够的节点和连接关系")

    source_name = "冒烟源工作流"
    source_workflow = deepcopy(template)
    source_workflow["name"] = source_name
    status, body = _request(url, "POST", "/api/canvas/workflows",
                            {"name": source_name, "workflow": source_workflow})
    if status != 200:
        raise RuntimeError(f"无法保存原始画布工作流：HTTP {status}")
    status, body = _request(url, path=f"/api/canvas/workflows/{quote(source_name, safe='')}")
    if status != 200 or json.loads(body) != source_workflow:
        raise RuntimeError("保存的原始画布工作流与示例配置不一致")

    status, body = _request(url, "POST", "/api/canvas/templates",
                            {"name": template_name, "workflow": template})
    if status != 200:
        raise RuntimeError(f"无法保存画布模板：HTTP {status} {body.decode(errors='replace')}")
    status, body = _request(url, path="/api/canvas/templates")
    if status != 200 or template_name not in json.loads(body):
        raise RuntimeError("工作流模板列表未显示刚保存的模板")
    status, body = _request(url, path=f"/api/canvas/templates/{quote(template_name, safe='')}")
    saved = json.loads(body) if status == 200 else {}
    if saved.get("workflow") != template:
        raise RuntimeError("模板查看结果没有完整保留节点配置和连接关系")

    status, body = _request(url, "POST", f"/api/canvas/templates/{quote(template_name, safe='')}/rename",
                            {"newName": renamed_template})
    if status != 200:
        raise RuntimeError(f"无法重命名工作流模板：HTTP {status}")
    status, body = _request(url, path="/api/canvas/templates")
    names = json.loads(body) if status == 200 else []
    if renamed_template not in names or template_name in names:
        raise RuntimeError("模板重命名后列表未更新")

    route = f"/api/canvas/templates/{quote(renamed_template, safe='')}/workflows"
    status, body = _request(url, "POST", route, {"name": workflow_name})
    if status != 200:
        raise RuntimeError(f"无法从模板创建画布副本：HTTP {status} {body.decode(errors='replace')}")
    copy = json.loads(body).get("workflow")
    if not isinstance(copy, dict) or copy.get("name") != workflow_name:
        raise RuntimeError("模板副本没有返回可编辑的工作流配置")
    if copy["nodes"] != template["nodes"] or copy.get("edges") != template.get("edges"):
        raise RuntimeError("模板副本没有保留原始节点及连接")

    result_node = next((node for node in copy["nodes"] if node["id"] == "triage_result"), None)
    if result_node is None:
        raise RuntimeError("多节点示例缺少可编辑的结果节点")
    result_node["template"] += "\n模板副本编辑：冒烟验证"
    status, body = _request(url, "POST", "/api/canvas/workflows",
                            {"name": workflow_name, "workflow": copy})
    if status != 200:
        raise RuntimeError(f"无法保存副本编辑：HTTP {status} {body.decode(errors='replace')}")
    status, body = _request(url, path=f"/api/canvas/workflows/{quote(workflow_name, safe='')}")
    if status != 200 or json.loads(body) != copy:
        raise RuntimeError("重新加载的工作流副本没有保留节点编辑")

    inputs = {"ticket": "Urgent outage: customers cannot sign in because the service is down."}
    status, body = _request(url, "POST", "/api/canvas/runs", {"workflow": copy, "inputs": inputs})
    if status != 202:
        raise RuntimeError(f"编辑后的模板副本未能启动执行器：HTTP {status}")
    run_id = json.loads(body)["run_id"]
    deadline = monotonic() + 10
    while monotonic() < deadline:
        status, body = _request(url, path=f"/api/canvas/runs/{run_id}")
        if status != 200:
            raise RuntimeError("无法读取模板副本的运行状态")
        run = json.loads(body)
        if run["status"] not in ("queued", "running"):
            break
        sleep(0.05)
    else:
        raise RuntimeError("模板副本执行超时")
    if run["status"] != "complete":
        raise RuntimeError(f"模板副本执行失败：{run.get('error') or run['status']}")
    completed = {event["step"]: event for event in run["events"]
                 if event.get("status") == "complete" and "step" in event}
    if set(completed) != expected_nodes or set(run["outputs"]) != expected_nodes:
        raise RuntimeError("模板副本没有为所有已配置节点记录实际运行结果")
    if any(not str(event.get("output", "")).strip() for event in completed.values()):
        raise RuntimeError("模板副本有节点没有生成可见输出")
    if "technical" not in str(run["outputs"].get("classify_ticket")):
        raise RuntimeError("画布执行器没有生成预期的技术工单分类")
    if "模板副本编辑：冒烟验证" not in str(run["outputs"].get("triage_result")):
        raise RuntimeError("实际节点输出没有反映模板副本中的编辑")

    status, body = _request(url, path=f"/api/canvas/workflows/{quote(source_name, safe='')}")
    if status != 200 or json.loads(body) != source_workflow:
        raise RuntimeError("编辑并运行模板副本后，原始画布工作流发生了变化")
    status, body = _request(url, path=f"/api/canvas/templates/{quote(renamed_template, safe='')}")
    if status != 200 or json.loads(body).get("workflow") != template:
        raise RuntimeError("编辑并运行模板副本后，已重命名的原模板发生了变化")

    status, body = _request(url, "POST", f"/api/canvas/templates/{quote(renamed_template, safe='')}/delete", {})
    if status != 200:
        raise RuntimeError("无法删除已重命名的工作流模板")
    status, body = _request(url, path="/api/canvas/templates")
    if status != 200 or renamed_template in json.loads(body):
        raise RuntimeError("删除后的模板仍出现在列表中")
    print(f"可复用模板冒烟通过：保存、重命名、创建副本、编辑及 {len(completed)} 个节点的真实运行结果均已检查。")


def _run_browser_workflow(url, favorite_workflow_name):
    script = ROOT / "workflow_studio" / "gallery_browser_smoke.mjs"
    temporary_root = ROOT / ".tmp"
    environment = os.environ.copy()
    environment["TMPDIR"] = str(temporary_root)
    environment.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(temporary_root / "ms-playwright"))
    try:
        completed = subprocess.run(
            ["node", str(script), url, favorite_workflow_name], cwd=ROOT, check=True, capture_output=True,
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
        favorite_workflow_name = "offline-ticket-triage"
        fixture = ROOT / "workflows" / f"{favorite_workflow_name}.yaml"
        workflows = project / "workflows"
        workflows.mkdir()
        (workflows / fixture.name).write_bytes(fixture.read_bytes())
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
            status, body = _request(url, "POST", "/api/workflow-favorites", {
                "kind": "workflow", "name": favorite_workflow_name, "favorite": True,
            })
            if status != 200:
                raise RuntimeError(f"无法为首页收藏冒烟准备工作流：HTTP {status}")
            _run_starter_workflow(url)
            _run_saved_template_workflow(url)
            _run_browser_workflow(url, favorite_workflow_name)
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
