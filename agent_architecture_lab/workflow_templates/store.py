"""Persistent templates for editable canvas workflows."""

import os
import threading
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from agent_architecture_lab.workflow_canvas.engine import dump_workflow, load_workflow, validate_workflow
from agent_architecture_lab.workflow_canvas.store import CanvasWorkflowStore


class WorkflowTemplateStore:
    """Store reusable workflow definitions beneath a project directory."""

    def __init__(self, project_root):
        self.project = Path(project_root).resolve(strict=True)
        self.directory = self.project / ".workflow-studio" / "workflow-templates"
        current = self.project
        for part in (".workflow-studio", "workflow-templates"):
            current = current / part
            if current.is_symlink():
                raise ValueError("工作流模板目录不能使用符号链接")
            current.mkdir(exist_ok=True)
            try:
                current.resolve(strict=True).relative_to(self.project)
            except ValueError:
                raise ValueError("工作流模板必须保存在项目目录内") from None
        self._lock = threading.RLock()

    @staticmethod
    def _validate_name(name):
        return CanvasWorkflowStore._validate_name(name)

    def _path(self, name):
        return self.directory / f"{self._validate_name(name)}.yaml"

    def list(self):
        with self._lock:
            names = []
            for path in self.directory.glob("*.yaml"):
                if not path.is_file() or path.is_symlink():
                    continue
                try:
                    self._validate_name(path.stem)
                except ValueError:
                    continue
                names.append(path.stem)
            return sorted(names)

    def get(self, name):
        """Return a template's display name and complete workflow definition."""
        name = self._validate_name(name)
        return {"name": name, "workflow": self.load(name)}

    def load(self, name):
        """Load a reusable workflow definition, including its graph and layout."""
        path = self._path(name)
        with self._lock:
            if not path.is_file() or path.is_symlink():
                raise FileNotFoundError("未找到工作流模板")
            return load_workflow(path)

    def save(self, name, workflow):
        """Create or replace a named template from a validated canvas workflow."""
        path = self._path(name)
        validated = validate_workflow(workflow)
        temporary = self.directory / f".{path.stem}.{uuid4().hex}.tmp"
        with self._lock:
            if path.is_symlink() or temporary.is_symlink():
                raise ValueError("工作流模板不能覆盖符号链接")
            try:
                with temporary.open("x", encoding="utf-8") as stream:
                    stream.write(dump_workflow(validated))
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        return validated

    def rename(self, old_name, new_name):
        """Rename a template without replacing an existing template."""
        source, target = self._path(old_name), self._path(new_name)
        if source == target:
            return self.load(old_name)
        with self._lock:
            if source.is_symlink() or target.is_symlink():
                raise ValueError("工作流模板不能使用符号链接")
            if not source.is_file():
                raise FileNotFoundError("未找到工作流模板")
            try:
                os.link(source, target)
            except FileExistsError:
                raise ValueError("同名工作流模板已存在") from None
            source.unlink()
            return load_workflow(target)

    def delete(self, name):
        """Delete a saved template."""
        path = self._path(name)
        with self._lock:
            if path.is_symlink():
                raise ValueError("工作流模板不能使用符号链接")
            try:
                path.unlink()
            except FileNotFoundError:
                raise FileNotFoundError("未找到工作流模板") from None
        return name

    def create_workflow(self, template_name, workflow_name):
        """Create an editable canvas workflow as an independent template copy."""
        template = self.load(template_name)
        workflow_name = CanvasWorkflowStore._validate_name(workflow_name)
        workflows = CanvasWorkflowStore(self.project)
        if workflow_name in workflows.list():
            raise ValueError("同名工作流已存在")
        workflow = deepcopy(template)
        workflow["name"] = workflow_name
        return workflows.save(workflow_name, workflow)
