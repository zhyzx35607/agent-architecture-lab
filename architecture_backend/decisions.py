"""Persistent architecture decision records."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from architecture_backend.comparison import compare_architectures


_DIMENSION_KEYS = {"components", "flow", "memory", "tools"}
_MAX_CONCLUSION_LENGTH = 2000
_MAX_RATIONALE_LENGTH = 10000


class ArchitectureDecisionStore:
    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory) / ".workflow-studio" / "architecture-decisions"

    def create(
        self,
        first_id: str,
        second_id: str,
        selected_id: str,
        dimensions: list[str] | tuple[str, ...],
        conclusion: str,
        rationale: str = "",
    ) -> dict[str, Any]:
        if not isinstance(first_id, str) or not isinstance(second_id, str):
            raise ValueError("Architecture IDs must be strings")
        if first_id == second_id:
            raise ValueError("Choose two different architectures")
        if not isinstance(selected_id, str) or selected_id not in {first_id, second_id}:
            raise ValueError("Selected architecture must be one of the compared architectures")
        if isinstance(dimensions, str) or not isinstance(dimensions, (list, tuple)):
            raise ValueError("Dimensions must be a non-empty sequence of keys")
        if not dimensions or any(not isinstance(key, str) or key not in _DIMENSION_KEYS for key in dimensions):
            raise ValueError("Dimensions must contain valid comparison keys")
        if len(set(dimensions)) != len(dimensions):
            raise ValueError("Dimensions must not contain duplicates")

        conclusion = self._validated_text(conclusion, "Conclusion", _MAX_CONCLUSION_LENGTH)
        rationale = self._validated_text(
            rationale, "Rationale", _MAX_RATIONALE_LENGTH, allow_empty=True
        )

        comparison = compare_architectures(first_id, second_id)
        selected_dimensions = set(dimensions)
        record = {
            "id": uuid.uuid4().hex,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "first": comparison["first"],
            "second": comparison["second"],
            "selected_id": selected_id,
            "dimensions": [
                row for row in comparison["differences"] if row["key"] in selected_dimensions
            ],
            "conclusion": conclusion,
            "rationale": rationale,
        }

        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{record['id']}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    @staticmethod
    def _validated_text(
        value: str, label: str, max_length: int, *, allow_empty: bool = False
    ) -> str:
        if not isinstance(value, str):
            raise ValueError(f"{label} must be a string")
        value = value.strip()
        if not value and not allow_empty:
            raise ValueError(f"{label} must not be empty")
        if len(value) > max_length:
            raise ValueError(f"{label} must be at most {max_length} characters")
        return value

    def list(self) -> list[dict[str, Any]]:
        if not self.directory.is_dir():
            return []
        records = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in self.directory.glob("*.json")
            if path.is_file()
        ]
        return sorted(records, key=lambda record: (record["created_at"], record["id"]), reverse=True)

    def get(self, record_id: str) -> dict[str, Any] | None:
        if not isinstance(record_id, str) or len(record_id) != 32:
            return None
        try:
            int(record_id, 16)
        except ValueError:
            return None
        path = self.directory / f"{record_id}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def markdown(self, record_id: str) -> str | None:
        record = self.get(record_id)
        if record is None:
            return None

        first = record["first"]
        second = record["second"]
        selected = first if record["selected_id"] == first["id"] else second
        lines = [
            "# 架构决策记录",
            "",
            f"- 方案一：{first['name']}（`{first['id']}`）",
            f"- 方案二：{second['name']}（`{second['id']}`）",
            f"- 所选方案：{selected['name']}（`{selected['id']}`）",
            f"- 日期：{record['created_at']}",
            "",
            "## 维度比较",
        ]
        for row in record["dimensions"]:
            lines.extend(
                [
                    "",
                    f"### {row['label']}",
                    f"**{first['name']}**",
                    self._markdown_content(row["first"]),
                    f"**{second['name']}**",
                    self._markdown_content(row["second"]),
                ]
            )
        lines.extend(["", "## 结论", "", record["conclusion"], "", "## 补充理由", "", record["rationale"], ""])
        return "\n".join(lines)

    @staticmethod
    def _markdown_content(value: Any) -> str:
        if isinstance(value, (list, tuple)):
            items = [str(item) for item in value]
            return "\n".join(f"- {item}" for item in items) if items else "- （无相关内容）"
        return f"- {value}" if value else "- （无相关内容）"
