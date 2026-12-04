"""Run the editor launch paths and example workflow against the real model API."""

import json
import os
import re
import socket
import subprocess
import sys
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep
from urllib.parse import urlsplit

from replay_viewer import make_server as make_replay_server
from workflow_studio import make_server

_ROOT = Path(__file__).resolve().parents[1]
_NOTES = "The workflow editor now drafts release briefings. Next, add retry controls.\n"


def _request(url, method="GET", path="/", payload=None):
    parsed = urlsplit(url)
    connection = HTTPConnection(parsed.hostname, parsed.port, timeout=120)
    try:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _check_editor_and_run(url, directory):
    status, page = _request(url)
    if status != 200 or b"Workflow Studio" not in page or b'id="run"' not in page:
        raise RuntimeError("Editor page did not load")

    status, payload = _request(url, path="/api/example")
    if status != 200:
        raise RuntimeError("Example workflow did not load")
    workflow = json.loads(payload)
    status, payload = _request(url, "POST", "/api/run", {"workflow": workflow})
    if status != 200:
        raise RuntimeError("Example workflow did not start")

    events = [json.loads(line) for line in payload.splitlines()]
    failure = next((event for event in events if event.get("status") == "error"), None)
    if failure:
        detail = failure.get("error", "")
        if re.fullmatch(r"Model request failed \([a-z_]+(?:, HTTP [0-9]{3})?\)", detail):
            raise RuntimeError(f"Live model request failed: {detail}")
        raise RuntimeError("Example workflow returned an error")
    completed = {event["step"]: event for event in events
                 if event.get("status") == "complete" and "step" in event}
    if (not events or events[-1].get("status") != "finished"
            or not {"read_notes", "draft_briefing", "write_briefing"}.issubset(completed)
            or not completed["draft_briefing"].get("output", "").strip()):
        raise RuntimeError("Example did not complete with a model response")

    output = directory / "release-briefing.md"
    if (completed["read_notes"].get("output") != _NOTES or not output.is_file()
            or output.read_text(encoding="utf-8") != completed["write_briefing"].get("output")):
        raise RuntimeError("Example did not write its Markdown output")


def _serve(server):
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    return thread


def _free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _check_app_launch_action():
    with TemporaryDirectory(prefix="workflow-studio-launch-") as temporary:
        directory = Path(temporary)
        (directory / "project-notes.md").write_text(_NOTES, encoding="utf-8")
        studio = make_server(directory, port=8766)
        replay = make_replay_server(directory, port=0)
        studio_thread, replay_thread = _serve(studio), _serve(replay)
        try:
            replay_url = f"http://127.0.0.1:{replay.server_port}/"
            status, page = _request(replay_url, path="/replay")
            launch_url = b'href="http://127.0.0.1:8766/">Open Workflow Studio</a>'
            if status != 200 or launch_url not in page:
                raise RuntimeError("Workflow Studio launch action is missing")
            _check_editor_and_run("http://127.0.0.1:8766/", directory)
        finally:
            for server, thread in ((replay, replay_thread), (studio, studio_thread)):
                server.shutdown()
                thread.join()
                server.server_close()


def _check_serve_command():
    with TemporaryDirectory(prefix="workflow-studio-serve-") as temporary:
        directory = Path(temporary)
        (directory / "project-notes.md").write_text(_NOTES, encoding="utf-8")
        port = _free_port()
        url = f"http://127.0.0.1:{port}/"
        process = subprocess.Popen(
            [sys.executable, "-m", "workflow_studio", "serve", "--directory", str(directory),
             "--port", str(port)],
            cwd=_ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("python -m workflow_studio serve exited before opening the editor")
                try:
                    status, page = _request(url)
                    if status == 200 and b"Workflow Studio" in page:
                        break
                except OSError:
                    pass
                sleep(0.1)
            else:
                raise RuntimeError("python -m workflow_studio serve did not open the editor")
            _check_editor_and_run(url, directory)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("Set OPENAI_API_KEY to run this live smoke check.")
    try:
        _check_app_launch_action()
        print("App launch action: editor opened; example returned a model response and wrote Markdown.")
        _check_serve_command()
        print("Serve command: editor opened; example returned a model response and wrote Markdown.")
    except RuntimeError as error:
        raise SystemExit(f"Workflow Studio live smoke failed: {error}") from None


if __name__ == "__main__":
    main()
