"""Thread-safe, atomic persistence for saved workflow favorites."""

import json
import re
import threading
from pathlib import Path
from uuid import uuid4

from agent_architecture_lab.workflow_canvas.store import CanvasWorkflowStore

_WORKFLOW_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class WorkflowFavoritesStore:
    """Store workflow references in the selected project's Workflow Studio state."""

    def __init__(self, project_root):
        self.project = Path(project_root).resolve(strict=True)
        self.directory = self.project / ".workflow-studio"
        if self.directory.is_symlink():
            raise ValueError("工作流收藏目录不能使用符号链接")
        self.directory.mkdir(exist_ok=True)
        try:
            self.directory.resolve(strict=True).relative_to(self.project)
        except ValueError:
            raise ValueError("工作流收藏必须保存在项目目录内") from None
        self.path = self.directory / "workflow-favorites.json"
        self._lock = threading.RLock()

    @staticmethod
    def _validate_reference(kind, name):
        if kind == "workflow":
            if not isinstance(name, str) or not _WORKFLOW_NAME.fullmatch(name):
                raise ValueError("工作流名称无效")
        elif kind == "canvas":
            CanvasWorkflowStore._validate_name(name)
        else:
            raise ValueError("工作流类型必须是 workflow 或 canvas")
        return {"kind": kind, "name": name}

    def _read(self):
        if self.path.is_symlink():
            raise ValueError("工作流收藏文件不能是符号链接")
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except json.JSONDecodeError:
            raise ValueError("工作流收藏文件格式无效") from None
        if not isinstance(data, list):
            raise ValueError("工作流收藏文件格式无效")

        references = []
        seen = set()
        for entry in data:
            if not isinstance(entry, dict):
                raise ValueError("工作流收藏文件格式无效")
            reference = self._validate_reference(entry.get("kind"), entry.get("name"))
            key = (reference["kind"], reference["name"])
            if key not in seen:
                references.append(reference)
                seen.add(key)
        return sorted(references, key=lambda item: (item["kind"], item["name"]))

    def list(self):
        with self._lock:
            return self._read()

    def set_favorite(self, kind, name, favorite):
        reference = self._validate_reference(kind, name)
        if type(favorite) is not bool:
            raise ValueError("favorite 必须是布尔值")

        with self._lock:
            references = self._read()
            key = (kind, name)
            current = {(item["kind"], item["name"]) for item in references}
            if favorite and key not in current:
                references.append(reference)
            elif not favorite and key in current:
                references = [item for item in references
                              if (item["kind"], item["name"]) != key]
            references.sort(key=lambda item: (item["kind"], item["name"]))
            self._write(references)
            return references

    def _write(self, references):
        if self.path.is_symlink():
            raise ValueError("工作流收藏文件不能是符号链接")
        temporary = self.directory / f".workflow-favorites.{uuid4().hex}.tmp"
        serialized = json.dumps(references, ensure_ascii=False, indent=2) + "\n"
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                stream.write(serialized)
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)
