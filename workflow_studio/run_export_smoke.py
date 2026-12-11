"""启动真实本地工作流并检查运行详情的 Markdown、CSV 导出。"""

import csv
import http.client
import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workflow_studio import make_server


def _request(url, method="GET", path="/", payload=None):
    parsed = urlsplit(url)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.getheaders(), response.read()
    finally:
        connection.close()


def _assert(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    with TemporaryDirectory(prefix=".run-export-", dir=ROOT) as temporary:
        project = Path(temporary)
        server = make_server(project, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        url = f"http://{host}:{port}/"
        try:
            workflow = {
                "name": "运行导出验收",
                "nodes": [{
                    "id": "deliver_result",
                    "label": "交付摘要",
                    "type": "output",
                    "template": "离线复盘内容已生成",
                }],
                "edges": [],
            }
            status, _, body = _request(url, "POST", "/api/canvas/runs",
                                       {"workflow": workflow, "inputs": {}})
            _assert(status == 202, f"无法启动真实工作流：HTTP {status} {body.decode(errors='replace')}")
            run_id = json.loads(body)["run_id"]

            for _ in range(200):
                status, _, body = _request(url, path=f"/api/canvas/runs/{run_id}")
                _assert(status == 200, "无法读取真实运行详情")
                run = json.loads(body)
                if run["status"] not in {"queued", "running"}:
                    break
                sleep(0.05)
            else:
                raise RuntimeError("工作流在 10 秒内未结束")
            _assert(run["status"] == "complete", f"真实工作流运行失败：{run.get('error') or run['status']}")

            status, _, page = _request(url, path=run["detail_url"])
            page_text = page.decode("utf-8")
            _assert(status == 200 and "工作流运行详情" in page_text, "无法打开运行详情页")
            _assert("导出 Markdown" in page_text and "导出 CSV" in page_text,
                    "运行详情页没有 Markdown 和 CSV 导出入口")

            _, _, detail_body = _request(url, path=f"/api/canvas/runs/{run_id}")
            detail = json.loads(detail_body)
            completed = next(event for event in reversed(detail["events"])
                             if event.get("step") == "deliver_result" and event.get("status") == "complete")

            markdown_path = project / "运行记录.md"
            status, headers, body = _request(
                url, path=f"/api/canvas/runs/{run_id}/export?format=markdown")
            _assert(status == 200, f"Markdown 导出失败：HTTP {status}")
            markdown_type = next(value for name, value in headers if name.lower() == "content-type")
            _assert(markdown_type.startswith("text/markdown"), "Markdown 导出 MIME 类型不正确")
            markdown_path.write_bytes(body)
            markdown = markdown_path.read_text(encoding="utf-8")
            _assert(all(value in markdown for value in
                        ("运行导出验收", "已完成", "交付摘要", "离线复盘内容已生成")),
                    "Markdown 文件缺少运行状态、步骤或步骤输出")
            start_time = datetime.fromisoformat(completed["started_at"].replace("Z", "+00:00"))
            end_time = datetime.fromisoformat(completed["ended_at"].replace("Z", "+00:00"))
            expected_times = [
                value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                for value in (start_time, end_time)
            ]
            _assert(all(value in markdown for value in expected_times),
                    "Markdown 文件没有包含可读步骤时间")

            csv_path = project / "运行记录.csv"
            status, headers, body = _request(
                url, path=f"/api/canvas/runs/{run_id}/export?format=csv")
            _assert(status == 200, f"CSV 导出失败：HTTP {status}")
            csv_type = next(value for name, value in headers if name.lower() == "content-type")
            _assert(csv_type.startswith("text/csv"), "CSV 导出 MIME 类型不正确")
            csv_path.write_bytes(body)
            with csv_path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            _assert(len(rows) == 1, "CSV 步骤清单没有恰好一条实际步骤记录")
            row = rows[0]
            _assert(any("deliver_result" in value for value in row.values()), "CSV 文件缺少步骤标识")
            _assert(any("交付摘要" in value for value in row.values()), "CSV 文件缺少可读步骤名称")
            _assert(any("已完成" in value for value in row.values()), "CSV 文件缺少可读状态")
            _assert(any("离线复盘内容已生成" in value for value in row.values()), "CSV 文件缺少步骤输出")
            _assert(all(value in " ".join(row.values()) for value in expected_times),
                    "CSV 文件没有包含可读步骤时间")
            print("运行记录导出冒烟检查通过：真实工作流已导出并读取 Markdown 与 CSV。")
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()


if __name__ == "__main__":
    main()
