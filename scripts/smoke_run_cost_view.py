"""启动真实应用，以本地工作流验证步骤用量、费用汇总和运行详情入口。"""

import http.client
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from time import sleep

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_architecture_lab.run_cost_view import summarize_run_cost
from workflow_studio import make_server


def request(port, method="GET", path="/", payload=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_summary_boundaries():
    run = {
        "events": [
            {"step": "repeat", "type": "prompt", "status": "complete", "model": "gpt-4o-mini",
             "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120, "source": "provider"}},
            {"step": "repeat", "type": "prompt", "status": "complete", "model": "gpt-4.1",
             "usage": {"input_tokens": 40, "output_tokens": 5, "total_tokens": 45, "source": "estimate"}},
            {"step": "repeat", "type": "prompt", "status": "complete", "model": "gpt-4.1",
             "usage": {"input_tokens": 900, "output_tokens": 300, "total_tokens": 1200, "source": "provider"},
             "reused": True},
            {"step": "cached", "type": "prompt", "status": "complete", "model": "gpt-4.1",
             "usage": {"input_tokens": 900, "output_tokens": 300, "total_tokens": 1200, "source": "provider"},
             "reused": True},
            {"step": "unpriced", "type": "prompt", "status": "complete", "model": "custom-local-model",
             "usage": {"input_tokens": 8, "output_tokens": 7, "total_tokens": 15, "source": "provider"}},
        ]
    }
    summary = summarize_run_cost(run)
    rows = {row["step"]: row for row in summary["rows"]}
    repeated = rows["repeat"]
    require(repeated["call_count"] == 2 and repeated["usage_source"] == "mixed",
            "重复步骤调用未按用量来源合并")
    require(repeated["input_tokens"] == 140 and repeated["output_tokens"] == 25
            and repeated["total_tokens"] == 165, "重复步骤用量未累加或重复结果被计入")
    expected_cost = round((100 * 0.15 + 20 * 0.60 + 40 * 2.00 + 5 * 8.00) / 1_000_000, 8)
    require(repeated["estimated_cost_usd"] == expected_cost and "累计 2 次调用" in repeated["explanation"],
            "重复步骤费用或累计调用说明错误")
    cached = rows["cached"]
    require(cached["model"] == "gpt-4.1" and cached["usage_source"] == "reused"
            and cached["total_tokens"] == 0 and cached["estimated_cost_usd"] == 0
            and "沿用上次结果" in cached["explanation"], "沿用步骤应显示模型来源但不重复计入用量")
    unknown = rows["unpriced"]
    require(unknown["total_tokens"] == 15 and unknown["estimated_cost_usd"] == 0
            and unknown["price_source"] == "unpriced", "未知模型用量被丢弃或错误计价")
    require(summary["total_tokens"] == 180 and summary["total_cost_usd"] == expected_cost,
            "重复步骤或未知模型的运行汇总总量错误")
    by_cost = summarize_run_cost(run, sort_by="cost", descending=True)["rows"]
    require(by_cost[0]["step"] == "repeat" and
            all(row["estimated_cost_usd"] == 0 for row in by_cost[1:]), "费用排序错误")


def main():
    parser = argparse.ArgumentParser(description="启动真实工作流并验证步骤用量与费用详情")
    parser.add_argument("--browser", action="store_true", help="额外使用本地 Chromium 验证详情页交互")
    args = parser.parse_args()
    check_summary_boundaries()
    api_key = os.environ.pop("OPENAI_API_KEY", None)
    try:
        with TemporaryDirectory(prefix=".run-cost-", dir=ROOT) as temporary:
            server = make_server(Path(temporary), 0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_address[1]
            try:
                workflow = {
                    "name": "步骤用量与费用本地样例",
                    "nodes": [
                        {"id": "z_draft", "type": "prompt", "model": "gpt-4o-mini",
                         "template": "为产品团队整理摘要：{{topic}}"},
                        {"id": "a_review", "type": "prompt", "model": "gpt-4.1",
                         "template": "复核以下摘要并给出建议：{{input}}"},
                        {"id": "deliver", "type": "output", "template": "{{input}}"},
                    ],
                    "edges": [
                        {"from": "z_draft", "to": "a_review"},
                        {"from": "a_review", "to": "deliver"},
                    ],
                }
                status, body = request(port, "POST", "/api/canvas/runs", {
                    "workflow": workflow, "inputs": {"topic": "逐步骤比较模型用量，降低工作流运行费用。"},
                })
                require(status == 202, f"工作流启动失败：HTTP {status} {body.decode()}")
                run_id = json.loads(body)["run_id"]
                for _ in range(200):
                    status, body = request(port, path=f"/api/canvas/runs/{run_id}")
                    require(status == 200, "无法读取真实运行详情")
                    run = json.loads(body)
                    if run["status"] not in {"queued", "running"}:
                        break
                    sleep(0.05)
                else:
                    raise RuntimeError("本地工作流在 10 秒内未完成")
                require(run["status"] == "complete", f"工作流运行失败：{run.get('error') or run['status']}")

                summary = run["cost_summary"]
                rows = summary["rows"]
                require([row["step"] for row in rows] == ["z_draft", "a_review", "deliver"],
                        "费用汇总缺少步骤或执行顺序错误")
                rates = {"gpt-4o-mini": (0.15, 0.60), "gpt-4.1": (2.00, 8.00)}
                for row in rows[:2]:
                    require(row["input_tokens"] > 0 and row["output_tokens"] > 0, "模型步骤没有记录用量")
                    require(row["total_tokens"] == row["input_tokens"] + row["output_tokens"],
                            "模型步骤 token 合计错误")
                    input_rate, output_rate = rates[row["model"]]
                    expected = round((row["input_tokens"] * input_rate
                                      + row["output_tokens"] * output_rate) / 1_000_000, 8)
                    require(row["estimated_cost_usd"] == expected, "步骤费用与公开费率计算结果不符")
                    require(row["usage_source"] == "estimate" and row["price_source"] == "catalog"
                            and "本地文本估算" in row["explanation"], "未说明本地用量及费用估算来源")
                require(rows[2]["total_tokens"] == 0 and rows[2]["estimated_cost_usd"] == 0,
                        "输出步骤被计入模型用量")
                for field in ("input_tokens", "output_tokens", "tokens"):
                    row_field = "total_tokens" if field == "tokens" else field
                    require(summary[f"total_{field}"] == sum(row[row_field] for row in rows),
                            "总用量与步骤用量之和不符")
                total = round(sum(row["estimated_cost_usd"] for row in rows), 8)
                require(summary["total_cost_usd"] == total and total > 0 and summary["currency"] == "USD",
                        "运行总费用汇总错误")
                for sort_by, field in (("step", "step"), ("cost", "estimated_cost_usd"),
                                       ("tokens", "total_tokens")):
                    sorted_rows = summarize_run_cost(run, sort_by=sort_by, descending=True)["rows"]
                    require([row[field] for row in sorted_rows] == sorted(
                        (row[field] for row in rows), reverse=True), f"{sort_by} 排序错误")

                status, page = request(port, path=run["detail_url"])
                require(status == 200 and all(value in page.decode("utf-8") for value in
                        ("工作流运行详情", "runCostSummary", "RunCostView.render", "/run-cost-view/view.js")),
                        "运行详情页缺少步骤费用及排序入口")
                status, page = request(port, path="/canvas")
                require(status == 200 and "runCostSummary" in page.decode("utf-8"),
                        "画布运行详情未接入费用汇总")
                if args.browser:
                    base_url = f"http://127.0.0.1:{port}"
                    subprocess.run([
                        "node", str(ROOT / "scripts" / "smoke_run_cost_view_browser.mjs"),
                        base_url, run_id, temporary,
                    ], check=True, cwd=ROOT)
                for row in rows:
                    print(f"{row['step']} · {row['model'] or '未调用模型'} · "
                          f"{row['total_tokens']} tokens · ${row['estimated_cost_usd']:.8f}")
                print(f"运行费用冒烟检查通过：真实应用完成 3 步本地工作流，总费用估算 ${total:.8f} USD。")
            finally:
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()
    finally:
        if api_key is not None:
            os.environ["OPENAI_API_KEY"] = api_key


if __name__ == "__main__":
    main()
