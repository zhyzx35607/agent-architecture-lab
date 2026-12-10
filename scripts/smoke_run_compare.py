"""通过 Workflow Studio 的真实 HTTP 入口运行并比较两次工作流。"""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workflow_studio import load_workflow, make_server


WORKFLOW_PATH = ROOT / "agent_architecture_lab" / "workflow_gallery" / "workflows" / "offline-ticket-triage.yaml"
TICKETS = (
    "Urgent: I am locked out after resetting my password.",
    "Please refund a duplicate charge on my invoice.",
)


def request(base_url, method, path, payload=None):
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"} if body is not None else {}
    request = Request(base_url + path, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except HTTPError as error:
        return error.code, dict(error.headers), error.read()


def json_request(base_url, method, path, payload=None, expected=200):
    status, _, body = request(base_url, method, path, payload)
    if status != expected:
        raise RuntimeError(
            f"{method} {path} 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}"
        )
    return json.loads(body) if body else None


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def run_workflow(base_url, workflow, ticket):
    status, _, body = request(base_url, "POST", "/api/run", {
        "workflow": workflow,
        "inputs": {"ticket": ticket},
    })
    if status != 200:
        raise RuntimeError(f"POST /api/run 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}")
    events = [json.loads(line) for line in body.decode("utf-8").splitlines()]
    started = next((event for event in events if event.get("runId")), None)
    if started is None:
        raise RuntimeError("工作流运行入口没有返回运行编号")
    return started["runId"]


def main():
    workflow = load_workflow(WORKFLOW_PATH)
    workflow_name = "运行对比离线工单分流"
    workflow["name"] = workflow_name

    with TemporaryDirectory(prefix="run-compare-", dir=ROOT) as temporary:
        server = make_server(temporary, port=0)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        host, port = server.server_address
        base_url = f"http://{host}:{port}"
        try:
            home_status, _, home = request(base_url, "GET", "/")
            check(home_status == 200 and b"/run-compare" in home,
                  "Workflow Studio 工作台没有提供历史运行对比入口")

            run_ids = [run_workflow(base_url, workflow, ticket) for ticket in TICKETS]
            records = [json_request(base_url, "GET", f"/api/runs/{run_id}") for run_id in run_ids]
            history = json_request(base_url, "GET", "/api/full-runs")
            history_by_id = {run["id"]: run for run in history}
            check(all(run_id in history_by_id for run_id in run_ids),
                  "两次真实运行没有出现在历史列表中")

            expected_triage = (
                {"category": "account access", "priority": "high"},
                {"category": "billing", "priority": "normal"},
            )
            step_ids = [step["id"] for step in workflow["steps"]]
            for record, run_id, ticket, expected_output in zip(
                    records, run_ids, TICKETS, expected_triage):
                check(record.get("id") == run_id and record.get("workflow") == workflow_name
                      and record.get("status") == "complete",
                      f"运行详情没有保留正确的工作流和完成状态：{run_id}")
                check(record.get("inputs") == {"ticket": ticket},
                      f"运行详情没有保留原始输入：{run_id}")
                check(json.loads(record.get("outputs", {}).get(step_ids[0], "{}")) == expected_output,
                      f"真实步骤输出与输入内容不符：{run_id}")
                for step_id in step_ids:
                    completed = [event for event in record.get("events", [])
                                 if event.get("step") == step_id and event.get("status") == "complete"]
                    check(len(completed) == 1 and completed[0].get("output") == record["outputs"][step_id]
                          and isinstance(completed[0].get("duration_ms"), (int, float))
                          and completed[0]["duration_ms"] >= 0,
                          f"步骤详情缺少准确的输出、状态或耗时：{run_id} / {step_id}")
                    if step_id == step_ids[0]:
                        check(completed[0].get("input") == {"ticket": ticket},
                              f"分类步骤没有保留原始工单输入：{run_id}")
                    else:
                        check(ticket in completed[0].get("input", {}).get("content", ""),
                              f"结果步骤没有保留对应的工单输入：{run_id}")

            compare_path = f"/run-compare?first={run_ids[0]}&second={run_ids[1]}"
            page_status, page_headers, page = request(base_url, "GET", compare_path)
            check(page_status == 200 and "text/html" in page_headers.get("Content-Type", "")
                  and "utf-8" in page_headers.get("Content-Type", "").lower()
                  and "运行对比".encode() in page,
                  "两次运行的简体中文对比页面未能打开")

            comparison = json_request(
                base_url, "GET",
                f"/api/run-comparison?first={run_ids[0]}&second={run_ids[1]}",
            )
            check(comparison["first"]["inputs"] == {"ticket": TICKETS[0]}
                  and comparison["second"]["inputs"] == {"ticket": TICKETS[1]},
                  "对比结果中的运行输入顺序或内容不正确")
            check(comparison["first"]["outputs"] == records[0]["outputs"]
                  and comparison["second"]["outputs"] == records[1]["outputs"],
                  "对比结果中的步骤输出与单次运行详情不一致")
            check([step.get("id") for step in comparison.get("steps", [])] == step_ids,
                  "对比结果没有展示工作流的全部步骤")
            for step_id, step in zip(step_ids, comparison["steps"]):
                first_event_duration = completed_duration(records[0], step_id)
                second_event_duration = completed_duration(records[1], step_id)
                check(step["change"] == "changed"
                      and step["first"]["input"] == completed_input(records[0], step_id)
                      and step["second"]["input"] == completed_input(records[1], step_id)
                      and step["first"]["output"] == records[0]["outputs"][step_id]
                      and step["second"]["output"] == records[1]["outputs"][step_id]
                      and step["first"]["status"] == "complete"
                      and step["second"]["status"] == "complete"
                      and step["first"]["duration_ms"] == first_event_duration
                      and step["second"]["duration_ms"] == second_event_duration
                      and step["duration_delta_ms"] == round(second_event_duration - first_event_duration, 2),
                      f"步骤并排差异的输入、输出、状态或耗时与真实运行记录不一致：{step_id}")
            print("运行对比 HTTP 冒烟检查通过：真实执行两次、历史与详情记录、中文对比页、步骤输入输出和耗时差异均已核对。")
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

def completed_duration(record, step_id):
    return next(event["duration_ms"] for event in record["events"]
                if event.get("step") == step_id and event.get("status") == "complete")


def completed_input(record, step_id):
    return next(event["input"] for event in record["events"]
                if event.get("step") == step_id and event.get("status") == "complete")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, AssertionError, KeyError, TypeError, ValueError) as error:
        raise SystemExit(f"运行对比冒烟检查失败：{error}") from None
