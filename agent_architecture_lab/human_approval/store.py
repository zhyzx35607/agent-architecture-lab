"""Small JSON-backed run store for resumable human approval workflows."""

import json
import re
import threading
import uuid
from copy import deepcopy
from pathlib import Path

_RUN_ID = re.compile(r"^[a-f0-9]{32}$")
_MAX_NOTE_LENGTH = 2000
_SAVE_LOCK = threading.Lock()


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
                # Older run records predate annotations. Normalize them as they
                # enter the store so list and detail responses have one shape.
                record.setdefault("starred", False)
                record.setdefault("note", "")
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
        with _SAVE_LOCK:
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

    def update_notes(self, run_id, *, starred=None, note=None):
        """Update the user annotations stored alongside a canvas run."""
        record = self.get(run_id)
        if record is None:
            return None
        if starred is not None:
            if not isinstance(starred, bool):
                raise ValueError("starred 必须是布尔值")
            record["starred"] = starred
        if note is not None:
            if not isinstance(note, str):
                raise ValueError("note 必须是文本")
            if len(note) > _MAX_NOTE_LENGTH:
                raise ValueError(f"备注最多 {_MAX_NOTE_LENGTH} 个字符")
            record["note"] = note.strip()
        self.save(record)
        return deepcopy(record)

    def list(self):
        """Return runs newest first."""
        return sorted((deepcopy(record) for record in self.runs.values()),
                      key=lambda record: record.get("createdAt", ""), reverse=True)

    def recoverable(self):
        """Return runs saved in the middle of an approved continuation."""
        return [record for record in self.list()
                if record.get("status") == "running" and record.get("checkpoint")]
