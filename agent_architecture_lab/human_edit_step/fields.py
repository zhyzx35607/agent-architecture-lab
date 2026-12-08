"""Field-name validation shared by the canvas human-edit node."""

import re

_FIELD_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


def validate_editable_fields(fields, node_id):
    """Require a non-empty list of unique field names safe for workflow paths."""
    if (not isinstance(fields, list) or not fields
            or any(not isinstance(field, str) or not _FIELD_NAME.fullmatch(field) for field in fields)
            or len(fields) != len(set(fields))):
        raise ValueError(f"人工编辑节点 {node_id} 的 editable_fields 必须是非空且不重复的字段名列表")
    return fields
