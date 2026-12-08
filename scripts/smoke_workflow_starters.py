"""兼容入口：运行工作流模板库的真实服务端端到端冒烟验证。"""

from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


if __name__ == "__main__":
    subprocess.run(
        [sys.executable, "-m", "workflow_studio.gallery_smoke"],
        cwd=ROOT,
        check=True,
    )
