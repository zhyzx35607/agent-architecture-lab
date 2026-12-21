"""验证八个架构原型的离线演示，保留日志、轨迹和运行环境信息。"""

import argparse
from pathlib import Path
import platform
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument(
        "--output-dir", type=Path, metavar="目录",
        help="日志、轨迹和 summary.json 的输出目录（默认：保留在系统临时目录）",
    )
    parser.add_argument(
        "--timeout", type=float, default=60, metavar="秒数",
        help="每个原型的超时秒数（默认：60）",
    )
    parser.parse_args(argv)
    system = platform.system()
    print(f"实际平台：{system}；Python 版本：{platform.python_version()}", flush=True)
    if system != "Windows":
        print(f"当前为非 Windows 环境：本机 {system} 通过不等于 Windows 通过，请在 Windows 上另行验证。", flush=True)
    command = [
        sys.executable,
        "-X",
        "utf8",
        str(ROOT / "scripts" / "smoke_offline_demos_recovery.py"),
        *(sys.argv[1:] if argv is None else argv),
    ]
    return subprocess.run(command, cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
