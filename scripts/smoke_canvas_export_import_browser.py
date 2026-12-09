"""Run the canvas export/import browser smoke against two isolated projects."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workflow_studio import make_server


SCRIPT = ROOT / "agent_architecture_lab" / "workflow_canvas" / "browser_export_import_smoke.mjs"


def _start_server(directory):
    server = make_server(directory, port=0)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, thread, f"http://{host}:{port}"


def main():
    if not SCRIPT.is_file():
        raise SystemExit(f"找不到浏览器烟测脚本：{SCRIPT}")
    # Keep this smoke on the deterministic local executor even when the
    # developer shell happens to contain a model credential.
    os.environ.pop("OPENAI_API_KEY", None)
    with TemporaryDirectory(prefix="canvas-export-import-") as temporary:
        source_dir = Path(temporary) / "source-project"
        target_dir = Path(temporary) / "target-project"
        source_dir.mkdir()
        target_dir.mkdir()
        source_server, source_thread, source_url = _start_server(source_dir)
        target_server, target_thread, target_url = _start_server(target_dir)
        environment = os.environ.copy()
        environment.pop("OPENAI_API_KEY", None)
        try:
            subprocess.run(
                ["node", str(SCRIPT), source_url, target_url],
                cwd=ROOT,
                env=environment,
                check=True,
            )
        finally:
            for server, thread in ((target_server, target_thread), (source_server, source_thread)):
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()


if __name__ == "__main__":
    main()
