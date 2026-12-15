"""业务表单配置与工作流输入映射。"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from uuid import uuid4

import yaml

_NAME = re.compile(r"^[\w][\w-]{0,63}$")
_PRESET_NAME_MAX_LENGTH = 64
_FIELD_TYPES = {"text", "textarea", "number", "select"}
_PARAMETER_TYPES = {
    "text": {"string"}, "textarea": {"string"},
    "number": {"number", "integer"}, "select": {"string", "boolean"},
}
_EXAMPLE = Path(__file__).with_name("example.yaml")
_EXAMPLE_FILES = Path(__file__).with_name("examples")


def _validate_fields(workflow, input_names, fields):
    if not isinstance(input_names, list) or any(not isinstance(name, str) or not name for name in input_names):
        raise ValueError("工作流输入名称无效")
    if len(input_names) != len(set(input_names)):
        raise ValueError("工作流输入名称重复")
    if not isinstance(fields, list):
        raise ValueError("表单字段必须是列表")
    if len(fields) != len(input_names):
        raise ValueError("表单字段必须恰好覆盖全部工作流输入")

    parameters = workflow.get("parameters", {})
    if not isinstance(parameters, dict):
        raise ValueError("工作流参数配置无效")
    seen = set()
    normalized = []
    for field in fields:
        if not isinstance(field, dict):
            raise ValueError("表单字段配置无效")
        name = field.get("input")
        kind = field.get("type")
        label = field.get("label")
        description = field.get("description", "")
        if not isinstance(name, str) or name not in input_names:
            raise ValueError("表单字段必须映射到现有工作流输入")
        if name in seen:
            raise ValueError("表单字段不能重复映射同一工作流输入")
        if not isinstance(kind, str) or kind not in _FIELD_TYPES:
            raise ValueError("表单字段类型必须是单行文本、多行文本、数字或单选")
        if not isinstance(label, str) or not label.strip():
            raise ValueError("请为每个表单字段填写名称")
        if not isinstance(description, str):
            raise ValueError("表单字段说明必须是文字")
        parameter = parameters.get(name, {})
        parameter_type = parameter.get("type", "string") if isinstance(parameter, dict) else None
        if not isinstance(parameter_type, str) or parameter_type not in _PARAMETER_TYPES[kind]:
            raise ValueError(f"表单字段“{label}”的类型与工作流输入不兼容")
        if "required" in parameter and not isinstance(parameter["required"], bool):
            raise ValueError(f"工作流输入“{label}”的必填设置无效")
        result = {"input": name, "type": kind, "label": label, "description": description}
        if kind == "select":
            options = field.get("options")
            if (not isinstance(options, list) or not options or
                    any(not isinstance(option, str) or not option for option in options) or
                    len(options) != len(set(options))):
                raise ValueError(f"请为“{label}”填写不重复的单选项")
            if parameter_type == "boolean" and not set(options) <= {"true", "false"}:
                raise ValueError(f"“{label}”的布尔选项只能是 true 或 false")
            result["options"] = list(options)
        elif "options" in field:
            raise ValueError(f"“{label}”仅支持文本或数字，不应配置单选项")
        if "default" in field:
            if parameter_type == "boolean" and kind == "select":
                default = field["default"]
                if not isinstance(default, bool) or str(default).lower() not in result["options"]:
                    raise ValueError(f"请为“{label}”设置有效的布尔默认值")
            else:
                _validate_value(kind, field["default"], label, result.get("options"))
                if parameter_type == "integer" and (isinstance(field["default"], bool)
                                                       or not isinstance(field["default"], int)):
                    raise ValueError(f"“{label}”的默认值必须是整数")
            if parameter_type == "integer" and not isinstance(field["default"], int):
                raise ValueError(f"“{label}”的默认值必须是整数")
            result["default"] = field["default"]
        elif "default" in parameter:
            _validate_value(kind, parameter["default"], label, result.get("options"))
            if parameter_type == "integer" and not isinstance(parameter["default"], int):
                raise ValueError(f"“{label}”的默认值必须是整数")
        seen.add(name)
        normalized.append(result)
    if seen != set(input_names):
        raise ValueError("表单字段必须恰好覆盖全部工作流输入")
    return normalized


def _validate_value(kind, value, label, options=None):
    if kind in {"text", "textarea"} and not isinstance(value, str):
        raise ValueError(f"“{label}”必须填写文字")
    if kind == "number" and (
        isinstance(value, bool) or not isinstance(value, (int, float)) or
        (isinstance(value, float) and not math.isfinite(value))
    ):
        raise ValueError(f"“{label}”必须填写有效数字")
    if kind == "select" and (not isinstance(value, str) or value not in options):
        raise ValueError(f"请为“{label}”选择列表中的选项")


def _preset_name(name):
    if not isinstance(name, str):
        raise ValueError("预设名称无效")
    normalized = name.strip()
    if (not normalized or len(normalized) > _PRESET_NAME_MAX_LENGTH or
            "/" in normalized or "\\" in normalized or
            any(ord(character) < 32 or ord(character) == 127 for character in normalized)):
        raise ValueError("预设名称无效")
    return normalized


def _sensitive_field(name, label):
    text = f"{name} {label}"
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text).casefold()
    words = set(re.findall(r"[a-z]+|[\u3400-\u9fff]+", text))
    if words & {"key", "token", "secret", "password", "credential", "credentials", "auth"}:
        return True
    compact = re.sub(r"[^a-z0-9\u3400-\u9fff]", "", text)
    if any(term in compact for term in (
        "apikey", "accesstoken", "refreshtoken", "privatetoken", "secretkey",
        "privatekey", "publickey", "clientkey", "sshkey", "encryptionkey",
        "signingkey", "密钥", "秘钥", "令牌", "密码", "密碼", "口令", "凭据", "憑據",
        "认证", "認證", "授权", "授權",
    )):
        return True
    return False


def _normalize_preset_schema(fields):
    if not isinstance(fields, list):
        raise ValueError("预设字段配置必须是列表")
    normalized = []
    seen = set()
    for field in fields:
        if not isinstance(field, dict):
            raise ValueError("预设字段配置无效")
        name = field.get("name", field.get("input"))
        label = field.get("label")
        kind = field.get("type")
        required = field.get("required", False)
        options = field.get("options", [])
        if not isinstance(name, str) or not name.strip() or name in seen:
            raise ValueError("预设字段名称无效或重复")
        if not isinstance(label, str) or not label.strip():
            raise ValueError("预设字段标签无效")
        if not isinstance(kind, str) or kind not in _FIELD_TYPES:
            raise ValueError("预设字段类型无效")
        if not isinstance(required, bool):
            raise ValueError("预设字段必填设置无效")
        if not isinstance(options, list):
            raise ValueError("预设字段选项无效")
        if kind == "select":
            if (not options or any(not isinstance(option, str) or not option for option in options)
                    or len(options) != len(set(options))):
                raise ValueError("预设单选字段选项无效")
        elif options:
            raise ValueError("非单选字段不能配置选项")
        seen.add(name)
        normalized.append({
            "name": name,
            "label": label,
            "type": kind,
            "required": required,
            "options": list(options),
        })
    return normalized


def _normalize_preset_values(values, schema, *, strict=False):
    if not isinstance(values, dict):
        raise ValueError("预设值必须是对象")
    fields_by_name = {field["name"]: field for field in schema}
    normalized = {}
    for name, value in values.items():
        if not isinstance(name, str):
            raise ValueError("预设字段名称无效")
        field = fields_by_name.get(name)
        if field is None:
            if strict:
                raise ValueError("预设包含未知字段")
            raise ValueError("预设包含未知字段")
        if _sensitive_field(field["name"], field["label"]):
            if strict:
                raise ValueError("预设记录包含敏感字段值")
            continue
        if field["type"] == "select" and isinstance(value, bool) and set(field["options"]) <= {"true", "false"}:
            value = str(value).lower()
        try:
            _validate_value(field["type"], value, field["label"], field["options"])
        except ValueError:
            raise ValueError(f"预设字段“{field['label']}”的值无效") from None
        if field["required"] and field["type"] in {"text", "textarea"} and value == "":
            raise ValueError(f"预设字段“{field['label']}”的值无效")
        normalized[name] = value
    return normalized


class WorkflowFormStore:
    """在项目目录 .agent-lab/workflow_forms 中保存表单侧车配置。"""

    def __init__(self, project_root):
        self.project = Path(project_root).resolve(strict=True)
        self.root = self.project / ".agent-lab" / "workflow_forms"
        if not self.project.is_dir():
            raise ValueError("项目目录无效")
        for directory in (self.project / ".agent-lab", self.root,
                          self.root / "forms", self.root / "presets"):
            if directory.is_symlink():
                raise ValueError("表单配置不能使用符号链接")
            directory.mkdir(exist_ok=True)
            try:
                directory.resolve(strict=True).relative_to(self.project)
            except ValueError:
                raise ValueError("表单配置必须保存在项目目录中") from None
        self.forms = self.root / "forms"
        self.presets = self.root / "presets"

    def _preset_path(self, workflow_name):
        if not isinstance(workflow_name, str) or not _NAME.fullmatch(workflow_name):
            raise ValueError("工作流名称无效")
        if self.presets.is_symlink():
            raise ValueError("预设配置不能使用符号链接")
        path = self.presets / f"{workflow_name}.json"
        if path.is_symlink():
            raise ValueError("预设配置不能使用符号链接")
        return path

    def _read_presets(self, workflow_name):
        path = self._preset_path(workflow_name)
        if not path.exists():
            return []
        if not path.is_file():
            raise ValueError("此工作流的预设记录格式无效")
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ValueError("无法读取此工作流的预设记录") from None
        if not isinstance(records, list):
            raise ValueError("此工作流的预设记录格式无效")
        normalized = []
        ids = set()
        names = set()
        for record in records:
            if not isinstance(record, dict) or set(record) != {"id", "name", "values", "schema"}:
                raise ValueError("此工作流的预设记录格式无效")
            preset_id = record.get("id")
            if not isinstance(preset_id, str) or not re.fullmatch(r"[0-9a-f]{32}", preset_id):
                raise ValueError("此工作流的预设记录格式无效")
            name = _preset_name(record.get("name"))
            schema = _normalize_preset_schema(record.get("schema"))
            values = _normalize_preset_values(record.get("values"), schema, strict=True)
            if preset_id in ids or name.casefold() in names:
                raise ValueError("此工作流的预设记录格式无效")
            ids.add(preset_id)
            names.add(name.casefold())
            normalized.append({"id": preset_id, "name": name, "values": values, "schema": schema})
        return normalized

    def _write_presets(self, workflow_name, records):
        path = self._preset_path(workflow_name)
        temporary = path.with_suffix(f".json.{uuid4().hex}.tmp")
        temporary.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)

    def list_presets(self, workflow_name):
        return self._read_presets(workflow_name)

    def save_preset(self, workflow_name, preset_name, fields, values):
        name = _preset_name(preset_name)
        schema = _normalize_preset_schema(fields)
        normalized_values = _normalize_preset_values(values, schema)
        records = self._read_presets(workflow_name)
        if any(record["name"].casefold() == name.casefold() for record in records):
            raise ValueError("预设名称已存在")
        record = {"id": uuid4().hex, "name": name, "values": normalized_values, "schema": schema}
        records.append(record)
        self._write_presets(workflow_name, records)
        return record

    def rename_preset(self, workflow_name, old_name, new_name):
        old_name = _preset_name(old_name)
        new_name = _preset_name(new_name)
        records = self._read_presets(workflow_name)
        record = next((item for item in records if item["name"].casefold() == old_name.casefold()), None)
        if record is None:
            raise ValueError("预设不存在")
        if any(item is not record and item["name"].casefold() == new_name.casefold() for item in records):
            raise ValueError("预设名称已存在")
        record["name"] = new_name
        self._write_presets(workflow_name, records)
        return record

    def delete_preset(self, workflow_name, preset_name):
        name = _preset_name(preset_name)
        records = self._read_presets(workflow_name)
        remaining = [record for record in records if record["name"].casefold() != name.casefold()]
        if len(remaining) == len(records):
            return False
        self._write_presets(workflow_name, remaining)
        return True

    def get(self, name):
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            return {"fields": []}
        path = self.forms / f"{name}.json"
        if not path.is_file() or path.is_symlink():
            return {"fields": []}
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ValueError("无法读取此工作流的表单配置") from None
        if not isinstance(record, dict) or not isinstance(record.get("fields"), list):
            raise ValueError("此工作流的表单配置格式无效")
        return {"fields": record["fields"]}

    def save(self, name, workflow, input_names, fields):
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("工作流名称无效")
        if fields == []:
            path = self.forms / f"{name}.json"
            if path.is_symlink():
                raise ValueError("表单配置不能覆盖符号链接")
            path.unlink(missing_ok=True)
            return {"fields": []}
        normalized = _validate_fields(workflow, input_names, fields)
        path = self.forms / f"{name}.json"
        if path.is_symlink():
            raise ValueError("表单配置不能覆盖符号链接")
        temporary = path.with_suffix(f".json.{uuid4().hex}.tmp")
        temporary.write_text(json.dumps({"fields": normalized}, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        temporary.replace(path)
        return {"fields": normalized}

    def install_example(self):
        with _EXAMPLE.open(encoding="utf-8") as stream:
            definition = yaml.safe_load(stream)
        name = "text-organizer"
        for source in _EXAMPLE_FILES.iterdir():
            if source.is_file() and not source.is_symlink():
                destination = self.root / "examples" / source.name
                if destination.parent.is_symlink():
                    raise ValueError("示例文件不能写入符号链接目录")
                if destination.is_symlink():
                    raise ValueError("示例文件不能覆盖符号链接")
                destination.parent.mkdir(exist_ok=True)
                destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        fields = [
            {"input": "title", "type": "text", "label": "整理结果标题",
             "description": "为本次整理结果填写一个简短标题。", "default": "本周工作整理"},
            {"input": "version", "type": "number", "label": "版本号",
             "description": "填写这份整理结果的版本。", "default": 1},
            {"input": "method", "type": "select", "label": "整理方式",
             "description": "选择整理后的呈现方式。", "default": "要点整理",
             "options": ["要点整理", "段落整理"]},
        ]
        return {"name": name, "workflow": definition, "fields": fields}


def map_inputs(workflow, input_names, fields, values):
    """Validate displayed form values and map them to the existing input names."""
    if not isinstance(values, dict):
        raise ValueError("请填写工作流运行表单")
    normalized = _validate_fields(workflow, input_names, fields)
    unknown = set(values) - {field["input"] for field in normalized}
    if unknown:
        raise ValueError("表单包含未知字段")
    parameters = workflow.get("parameters", {})
    mapped = {}
    for field in normalized:
        name = field["input"]
        parameter = parameters.get(name, {})
        if name in values:
            value = values[name]
        elif "default" in field:
            value = field["default"]
        elif "default" in parameter:
            value = parameter["default"]
        elif parameter.get("required", "default" not in parameter):
            raise ValueError(f"请填写“{field['label']}”")
        else:
            mapped[name] = ""
            continue
        required = parameter.get("required", "default" not in parameter)
        if required and field["type"] in {"text", "textarea"} and value == "":
            raise ValueError(f"请填写“{field['label']}”")
        kind = parameter.get("type", "string")
        if kind == "boolean" and field["type"] == "select":
            option = str(value).lower() if isinstance(value, bool) else value
            if not isinstance(option, str) or option not in field["options"]:
                raise ValueError(f"请为“{field['label']}”选择列表中的选项")
            value = option == "true"
        else:
            _validate_value(field["type"], value, field["label"], field.get("options"))
        if kind == "integer" and (isinstance(value, bool) or not isinstance(value, int)):
            raise ValueError(f"“{field['label']}”必须填写整数")
        if kind == "number" and isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"“{field['label']}”必须填写有效数字")
        mapped[name] = value
    return mapped


__all__ = ["WorkflowFormStore", "map_inputs"]
