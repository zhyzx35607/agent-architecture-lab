"""Persist editable canvas workflows in a Workflow Studio project."""

import os
import re
import threading
from pathlib import Path
from uuid import uuid4

from .engine import dump_workflow, load_workflow, validate_workflow

_NAME = re.compile(r"^[\w][\w（）-]{0,55}$", re.UNICODE)


class CanvasWorkflowStore:
    """Save validated canvas definitions under the selected project directory."""

    def __init__(self, project_root):
        self.project = Path(project_root).resolve(strict=True)
        self.directory = self.project / ".workflow-studio" / "canvas-workflows"
        self._lock = threading.RLock()
        current = self.project
        for part in (".workflow-studio", "canvas-workflows"):
            current = current / part
            if current.is_symlink():
                raise ValueError("画布工作流目录不能使用符号链接")
            current.mkdir(exist_ok=True)
            try:
                current.resolve(strict=True).relative_to(self.project)
            except ValueError:
                raise ValueError("画布工作流必须保存在项目目录内") from None

    @staticmethod
    def _validate_name(name):
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("工作流名称只能包含字母、数字、下划线、连字符和全角括号")
        return name

    def list(self):
        return sorted(path.stem for path in self.directory.glob("*.yaml")
                      if path.is_file() and not path.is_symlink() and _NAME.fullmatch(path.stem))

    def load(self, name):
        name = self._validate_name(name)
        path = self.directory / f"{name}.yaml"
        if not path.is_file() or path.is_symlink():
            raise FileNotFoundError("未找到已保存的画布工作流")
        return load_workflow(path)

    def save(self, name, workflow):
        name = self._validate_name(name)
        validated = validate_workflow(workflow)
        path = self.directory / f"{name}.yaml"
        temporary = self.directory / f".{name}.{uuid4().hex}.tmp"
        with self._lock:
            if path.is_symlink() or temporary.is_symlink():
                raise ValueError("画布工作流不能覆盖符号链接")
            temporary.write_text(dump_workflow(validated), encoding="utf-8")
            temporary.replace(path)
        return validated

    def create(self, name, workflow):
        """Create a workflow only if its name is still available."""
        name = self._validate_name(name)
        validated = validate_workflow(workflow)
        path = self.directory / f"{name}.yaml"
        temporary = self.directory / f".{name}.{uuid4().hex}.tmp"
        with self._lock:
            if path.is_symlink() or temporary.is_symlink():
                raise ValueError("画布工作流不能覆盖符号链接")
            try:
                with temporary.open("x", encoding="utf-8") as stream:
                    stream.write(dump_workflow(validated))
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    raise ValueError("同名工作流已存在") from None
            finally:
                temporary.unlink(missing_ok=True)
        return validated
