"""Run with python -m replay_viewer."""

import argparse
from pathlib import Path

from replay_viewer import make_server


def main():
    parser = argparse.ArgumentParser(description="Replay local architecture trace files")
    parser.add_argument("--traces", type=Path, default=Path("traces"))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with make_server(args.traces, args.port) as server:
        host, port = server.server_address
        print(f"Replay viewer at http://{host}:{port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
