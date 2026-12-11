"""在本地 Workflow Studio 中运行模型步骤并验证真实费用详情页。"""

import json
from decimal import Decimal
from http.client import HTTPConnection
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "agent_architecture_lab" / "run_cost_view" / "browser_smoke.mjs"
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


def _json(url, method, path, payload=None, expected=200):
    status, body = _request(url, method, path, payload)
    if status != expected:
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}")
    return json.loads(body) if body else None


def _start_run(url, workflow):
    started = _json(url, "POST", "/api/canvas/runs", {"workflow": workflow, "inputs": {}}, expected=202)
    run_id = started.get("id", started.get("run_id"))
    if not run_id:
        raise RuntimeError("启动工作流后没有返回运行编号")
    deadline = monotonic() + 20
    while monotonic() < deadline:
        run = _json(url, "GET", f"/api/canvas/runs/{run_id}")
        if run.get("status") == "complete":
            return run_id, run
        if run.get("status") in {"error", "rejected"}:
            raise RuntimeError(f"工作流运行失败：{run.get('error', '')}")
        sleep(0.05)
    raise RuntimeError(f"运行 {run_id} 未在时限内完成")


def _assert_priced_run(run):
    summary = run.get("cost_summary", {})
    steps = summary.get("steps", [])
    expected = {"brief", "review"}
    if {step.get("step") for step in steps} != expected:
        raise RuntimeError("运行详情没有汇总两个模型步骤")
    if any(step.get("source") != "estimate" or step.get("execution") != "offline_preview" for step in steps):
        raise RuntimeError("离线运行没有标明按内容估算的用量来源")
    if any(not step.get("pricing_source") or not isinstance(step.get("estimated_cost_usd"), (int, float))
           for step in steps):
        raise RuntimeError("已知价目模型没有提供费用估算或价目来源")
    totals = summary.get("totals", {})
    if not isinstance(totals.get("total_tokens"), int) or totals["total_tokens"] <= 0:
        raise RuntimeError("运行总用量缺失")
    expected_cost = round(sum(step["estimated_cost_usd"] for step in steps), 10)
    if totals.get("estimated_cost_usd") != expected_cost or expected_cost <= 0:
        raise RuntimeError("运行总费用与步骤估算不一致")
    return steps


def _assert_unpriced_run(run):
    summary = run.get("cost_summary", {})
    steps = summary.get("steps", [])
    if len(steps) != 1 or steps[0].get("step") != "unknown_model":
        raise RuntimeError("未知价目模型步骤没有保留在用量汇总中")
    if steps[0].get("total_tokens", 0) <= 0 or steps[0].get("source") != "estimate":
        raise RuntimeError("未知价目模型的用量估算缺失")
    if steps[0].get("estimated_cost_usd") is not None or summary.get("totals", {}).get("estimated_cost_usd") is not None:
        raise RuntimeError("未知价目模型不应生成费用或看似完整的总费用")
    if summary.get("unpriced_steps") != ["unknown_model"]:
        raise RuntimeError("运行详情没有指出无法估价的步骤")


def main():
    if not SCRIPT.is_file():
        raise SystemExit(f"找不到浏览器烟测脚本：{SCRIPT}")
    os.environ.pop("OPENAI_API_KEY", None)

    priced_workflow = {
        "name": "模型步骤费用汇总冒烟工作流",
        "nodes": [
            {"id": "brief", "type": "prompt", "model": "gpt-4o-mini", "template": "用一句话总结今天的天气。"},
            {"id": "review", "type": "prompt", "model": "gpt-4o", "template": "请仔细检查下面的长文本并给出清晰的摘要：" + "工作流步骤的费用由输入和输出 token 数及模型单价共同决定。" * 35},
        ],
        "edges": [],
    }
    unpriced_workflow = {
        "name": "未知价目用量保留冒烟工作流",
        "nodes": [{
            "id": "unknown_model", "type": "prompt", "model": "gpt-4o-mini-search-preview",
            "template": "总结这段搜索结果并说明主要事实。",
        }],
        "edges": [],
    }

    verify_root = ROOT / ".verify-temp"
    verify_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="run-cost-view-", dir=verify_root) as temporary:
        server = make_server(temporary, port=0)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        host, port = server.server_address
        url = f"http://{host}:{port}"
        try:
            priced_id, priced = _start_run(url, priced_workflow)
            unpriced_id, unpriced = _start_run(url, unpriced_workflow)
            steps = _assert_priced_run(priced)
            _assert_unpriced_run(unpriced)

            cost_order = [row["step"] for row in sorted(
                steps, key=lambda row: (-row["estimated_cost_usd"], row["step"]),
            )]
            token_order = [row["step"] for row in sorted(
                steps, key=lambda row: (-row["total_tokens"], row["step"]),
            )]
            step_order = sorted(row["step"] for row in steps)
            browser_env = os.environ.copy()
            browser_env.pop("OPENAI_API_KEY", None)
            subprocess.run([
                "node", str(SCRIPT), url, priced_id, unpriced_id,
                json.dumps({"cost": cost_order, "tokens": token_order, "step": step_order}, ensure_ascii=False),
            ], cwd=ROOT, env=browser_env, check=True)
            total = priced["cost_summary"]["totals"]
            amount = Decimal(str(total["estimated_cost_usd"]))
            print(
                "本地真实运行费用冒烟检查通过：详情页展示 2 个定价步骤、"
                f"{total['total_tokens']} tokens 和约 ${amount} USD；费用排序、步骤排序及未知价目提示均正常。"
            )
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
    try:
        verify_root.rmdir()
    except OSError:
        pass


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"运行费用冒烟检查失败：{error}") from None
