"""通过真实 Workflow Studio 服务和 Chromium 验证 Windows 首页恢复流程。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "workflow_studio" / "workflow_favorites_browser_smoke.mjs"
DEFAULT_OUTPUT = Path(gettempdir()) / "workflow-windows-home-recovery"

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


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="验证 Windows 首页启动、收藏、运行和刷新恢复，并保存脱敏截图。",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT,
        metavar="目录",
        help=f"截图输出目录（默认：{DEFAULT_OUTPUT}）",
    )
    return parser


def main(argv: list[str] | None = None) -> Path:
    args = _parser().parse_args(argv)
    if not SCRIPT.is_file():
        raise RuntimeError(f"找不到浏览器烟测脚本：{SCRIPT}")

    output_dir = args.output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    screenshot = output_dir / "windows-home-recovery.png"
    screenshot.unlink(missing_ok=True)
    os.environ.pop("OPENAI_API_KEY", None)
    temporary_root = Path(gettempdir())

    with TemporaryDirectory(
        prefix="workflow-windows-home-recovery-", dir=temporary_root
    ) as temporary:
        project = Path(temporary)
        workflows = project / "workflows"
        workflows.mkdir()
        (workflows / "daily-triage.yaml").write_text(
            WORKFLOW, encoding="utf-8", newline="\n"
        )
        (workflows / "other-triage.yaml").write_text(
            WORKFLOW.replace("收藏首页烟测工作流", "未收藏的辅助流程"),
            encoding="utf-8",
            newline="\n",
        )

        server = make_server(project, port=0)
        thread = Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        thread.start()
        host, port = server.server_address
        url = f"http://{host}:{port}"
        browser_env = os.environ.copy()
        browser_env.pop("OPENAI_API_KEY", None)
        browser_env.update(
            {key: str(temporary_root) for key in ("TMPDIR", "TEMP", "TMP")}
        )
        try:
            subprocess.run(
                ["node", str(SCRIPT), url, str(screenshot)],
                cwd=ROOT,
                env=browser_env,
                check=True,
            )
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    if not screenshot.is_file() or screenshot.stat().st_size < 100:
        raise RuntimeError(f"浏览器未生成有效截图：{screenshot}")
    if screenshot.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError(f"截图不是 PNG 文件：{screenshot}")
    return screenshot


if __name__ == "__main__":
    try:
        artifact = main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Windows 首页启动与刷新恢复冒烟检查失败：{error}") from None
    print(f"Windows 首页启动与刷新恢复冒烟验证通过，脱敏截图已保存：{artifact}")
