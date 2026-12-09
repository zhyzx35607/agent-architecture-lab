"""通过真实画布浏览器验证步骤操作说明可编辑、保存并随运行记录展示。"""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "agent_architecture_lab" / "workflow_canvas" / "browser_operation_guide_smoke.mjs"
sys.path.insert(0, str(ROOT))

from workflow_studio import make_server


def main():
    if not SCRIPT.is_file():
        raise SystemExit(f"找不到浏览器烟测脚本：{SCRIPT}")
    os.environ.pop("OPENAI_API_KEY", None)
    verify_root = ROOT / ".verify-temp"
    verify_root.mkdir(exist_ok=True)
    try:
        with TemporaryDirectory(prefix="workflow-operation-guide-", dir=verify_root) as temporary:
            server = make_server(temporary, port=0)
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            host, port = server.server_address
            try:
                subprocess.run(
                    ["node", str(SCRIPT), f"http://{host}:{port}"],
                    cwd=ROOT,
                    env={key: value for key, value in os.environ.items() if key != "OPENAI_API_KEY"},
                    check=True,
                )
            finally:
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()
    finally:
        try:
            verify_root.rmdir()
        except OSError:
            pass
    print("工作流步骤说明编辑、保存、重开及运行详情展示冒烟检查通过。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"工作流步骤说明浏览器烟测失败：{error}") from None
