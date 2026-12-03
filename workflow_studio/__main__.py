"""Start the Workflow Studio editor."""

import argparse
from pathlib import Path

from workflow_studio import make_server


def main():
    parser = argparse.ArgumentParser(description="Build and run a small file-to-briefing workflow")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="open the visual workflow editor")
    serve.add_argument("--directory", type=Path, default=Path.cwd(),
                       help="project directory whose files workflows may read or write")
    serve.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    with make_server(args.directory, args.port) as server:
        host, port = server.server_address
        print(f"Workflow Studio at http://{host}:{port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
