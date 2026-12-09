"""Small JSON-backed run store for resumable human approval workflows."""

import json
import re
import uuid
from copy import deepcopy
from pathlib import Path

_RUN_ID = re.compile(r"^[a-f0-9]{32}$")


class HumanApprovalRunStore:
    """Keep canvas run checkpoints under the selected Workflow Studio directory."""

    def __init__(self, root):
        root = Path(root).resolve(strict=True)
        state_root = root / ".workflow-studio"
        if state_root.is_symlink():
            raise ValueError("Workflow Studio state directory cannot be a symbolic link")
        state_root.mkdir(exist_ok=True)
        self.directory = state_root / "canvas-runs"
        if self.directory.is_symlink():
            raise ValueError("Canvas run directory cannot be a symbolic link")
        self.directory.mkdir(exist_ok=True)
        self.runs = {}
        for path in self.directory.glob("*.json"):
            if path.is_symlink() or not _RUN_ID.fullmatch(path.stem):
                continue
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(record, dict) and record.get("id") == path.stem:
                if record.get("status") == "running" and not record.get("checkpoint"):
                    record.update(status="interrupted", error="服务重启时运行尚未到达可恢复的审核点")
                    self.save(record)
                self.runs[path.stem] = record

    def save(self, record):
        """Atomically save one JSON-serializable run record."""
        run_id = record.get("id") if isinstance(record, dict) else None
        if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
            raise ValueError("Invalid canvas run id")
        path = self.directory / f"{run_id}.json"
        temporary = self.directory / f"{run_id}.{uuid.uuid4().hex}.tmp"
        if path.is_symlink():
            raise ValueError("Canvas run files cannot be symbolic links")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump(record, stream, ensure_ascii=False)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        self.runs[run_id] = deepcopy(record)

    def get(self, run_id):
        """Return an isolated run record, if present."""
        record = self.runs.get(run_id)
        return deepcopy(record) if record is not None else None

    def list(self):
        """Return runs newest first."""
        return sorted((deepcopy(record) for record in self.runs.values()),
                      key=lambda record: record.get("createdAt", ""), reverse=True)

    def recoverable(self):
        """Return runs saved in the middle of an approved continuation."""
        return [record for record in self.list()
                if record.get("status") == "running" and record.get("checkpoint")]
