"""通过真实 Workflow Studio 和 Chromium 验证工作台运行对比流程。"""

import os
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "agent_architecture_lab" / "workflow_canvas" / "browser_run_compare_smoke.mjs"
sys.path.insert(0, str(ROOT))

from scripts.smoke_run_compare import TICKETS, WORKFLOW_PATH, run_workflow
from workflow_studio import load_workflow, make_server


def main():
    if not SCRIPT.is_file():
        raise RuntimeError(f"找不到浏览器烟测脚本：{SCRIPT}")

    with TemporaryDirectory(prefix="run-compare-browser-", dir=ROOT) as temporary:
        server = make_server(temporary, port=0)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        host, port = server.server_address
        base_url = f"http://{host}:{port}"
        try:
            workflow = load_workflow(WORKFLOW_PATH)
            workflow["name"] = "运行对比工作台浏览器烟测"
            first_id = run_workflow(base_url, workflow, TICKETS[0])
            second_id = run_workflow(base_url, workflow, TICKETS[1])

            revised_workflow = deepcopy(workflow)
            revised_workflow["steps"] = [
                step for step in revised_workflow["steps"] if step["id"] != "save_handoff"
            ]
            revised_workflow["steps"].append({
                "id": "added_probe", "type": "offline_triage", "ticket": "{{input.ticket}}",
            })
            revised_id = run_workflow(base_url, revised_workflow, TICKETS[0])

            browser_env = os.environ.copy()
            browser_env.pop("OPENAI_API_KEY", None)
            subprocess.run(
                ["node", str(SCRIPT), base_url, first_id, second_id, revised_id],
                cwd=ROOT, env=browser_env, check=True,
            )
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    print("真实浏览器运行对比冒烟检查通过：已从工作台历史选择两次不同输入的运行，并核对运行与步骤差异内容。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"运行对比浏览器冒烟检查失败：{error}") from None
