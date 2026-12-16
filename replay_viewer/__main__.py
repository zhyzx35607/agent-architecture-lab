"""Run with python -m replay_viewer."""

import argparse
from pathlib import Path

from replay_viewer import make_server


class ChineseArgumentParser(argparse.ArgumentParser):
    def format_help(self) -> str:
        return (
            super().format_help()
            .replace("usage:", "用法：", 1)
            .replace("options:", "选项：", 1)
            .replace("show this help message and exit", "显示此帮助信息并退出")
        )


def main():
    parser = ChineseArgumentParser(description="本地比较工作区与架构轨迹回放服务")
    parser.add_argument("--traces", type=Path, default=Path("traces"), help="要读取的轨迹目录（默认：traces）")
    parser.add_argument("--port", type=int, default=8765, help="本地服务端口（默认：8765）")
    parser.add_argument("--workspace", type=Path, default=Path.cwd(),
                        help="要分析的本地项目目录（默认当前目录）")
    args = parser.parse_args()
    with make_server(args.traces, args.port, workspace=args.workspace) as server:
        host, port = server.server_address
        print(f"Replay viewer at http://{host}:{port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
