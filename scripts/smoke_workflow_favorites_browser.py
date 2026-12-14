"""通过本地 Workflow Studio 和 Chromium 验证首页收藏用户流程。"""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "workflow_studio" / "workflow_favorites_browser_smoke.mjs"
sys.path.insert(0, str(ROOT))

from workflow_studio import make_server


WORKFLOW = """name: 收藏首页烟测工作流
model: offline
parameters:
  ticket:
    type: string
    required: true
    default: URGENT invoice was charged twice
steps:
  - id: triage_ticket
    type: offline_triage
    ticket: "{{input.ticket}}"
"""


def main():
    if not SCRIPT.is_file():
        raise SystemExit(f"找不到浏览器烟测脚本：{SCRIPT}")
    os.environ.pop("OPENAI_API_KEY", None)
    temporary_root = Path(gettempdir())
    with TemporaryDirectory(prefix="workflow-favorites-browser-", dir=temporary_root) as temporary:
        project = Path(temporary)
        workflows = project / "workflows"
        workflows.mkdir()
        (workflows / "daily-triage.yaml").write_text(WORKFLOW, encoding="utf-8")
        (workflows / "other-triage.yaml").write_text(WORKFLOW.replace("收藏首页烟测工作流", "未收藏的辅助流程"), encoding="utf-8")

        server = make_server(project, port=0)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        host, port = server.server_address
        url = f"http://{host}:{port}"
        browser_env = os.environ.copy()
        browser_env.pop("OPENAI_API_KEY", None)
        browser_env.update({key: str(temporary_root) for key in ("TMPDIR", "TEMP", "TMP")})
        try:
            subprocess.run(["node", str(SCRIPT), url], cwd=ROOT, env=browser_env, check=True)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
    print("真实浏览器收藏冒烟验证通过：首页收藏、收藏筛选、打开配置、直接运行及刷新恢复均正常。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"首页收藏浏览器冒烟检查失败：{error}") from None
