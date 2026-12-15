"""Persistent architecture decision records."""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from architecture_backend.comparison import compare_architectures


_DIMENSION_KEYS = {"components", "flow", "memory", "tools"}
_MAX_CONCLUSION_LENGTH = 2000
_MAX_RATIONALE_LENGTH = 10000
_MAX_REVIEWERS_LENGTH = 1000
_MAX_RISK_LENGTH = 5000
_MAX_OWNER_LENGTH = 200
_FOLLOW_UP_FIELDS = {"reviewers", "risk", "owner", "due_date", "completed"}


def _parse_due_date(value: str) -> date:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("截止日期必须使用 YYYY-MM-DD 格式")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("截止日期必须是有效的日历日期") from exc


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

        conclusion = self._validated_text(conclusion, "决策结论", _MAX_CONCLUSION_LENGTH)
        rationale = self._validated_text(
            rationale, "补充理由", _MAX_RATIONALE_LENGTH, allow_empty=True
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
            "follow_up": {
                "reviewers": "",
                "risk": "",
                "owner": "",
                "due_date": "",
                "completed": False,
            },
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
            raise ValueError(f"{label}必须是文本")
        value = value.strip()
        if not value and not allow_empty:
            raise ValueError(f"{label}不能为空")
        if len(value) > max_length:
            raise ValueError(f"{label}不能超过 {max_length} 个字符")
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

    def update_follow_up(
        self, record_id: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        record = self.get(record_id)
        if record is None:
            return None
        if not isinstance(payload, dict) or set(payload) != _FOLLOW_UP_FIELDS:
            raise ValueError("评审跟进必须包含评审人、风险、负责人、截止日期和完成状态，且不能包含其他字段")

        follow_up = {
            "reviewers": self._validated_text(
                payload["reviewers"], "评审人", _MAX_REVIEWERS_LENGTH, allow_empty=True
            ),
            "risk": self._validated_text(
                payload["risk"], "风险", _MAX_RISK_LENGTH, allow_empty=True
            ),
            "owner": self._validated_text(
                payload["owner"], "负责人", _MAX_OWNER_LENGTH, allow_empty=True
            ),
            "due_date": self._validated_text(
                payload["due_date"], "截止日期", 10, allow_empty=True
            ),
            "completed": payload["completed"],
        }
        if follow_up["due_date"]:
            _parse_due_date(follow_up["due_date"])
        if not isinstance(follow_up["completed"], bool):
            raise ValueError("完成状态必须是布尔值")

        record["follow_up"] = follow_up
        path = self.directory / f"{record['id']}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    def markdown(self, record_id: str) -> str | None:
        record = self.get(record_id)
        if record is None:
            return None

        first = record["first"]
        second = record["second"]
        selected = first if record["selected_id"] == first["id"] else second
        follow_ups = self._follow_up_items(record.get("follow_up"))
        first_follow_up = follow_ups[0] if follow_ups else {}
        pending_follow_ups = [
            follow_up for follow_up in follow_ups if not follow_up.get("completed")
        ]
        title = record.get("title") or f"{first['name']} 与 {second['name']} 的架构决策"
        background = record.get("background") or record.get("rationale") or "（未填写背景）"
        rationale = record.get("rationale") or "（未填写补充理由）"
        risk = first_follow_up.get("risk") or "（未填写风险）"
        owner = first_follow_up.get("owner") or "（未指定负责人）"
        reviewers = first_follow_up.get("reviewers") or "（未指定评审人）"
        due_date = first_follow_up.get("due_date") or "（未设置截止日期）"
        lines = [
            "# 架构决策记录",
            "",
            f"- 方案一：{first['name']}（`{first['id']}`）",
            f"- 方案二：{second['name']}（`{second['id']}`）",
            f"- 所选方案：{selected['name']}（`{selected['id']}`）",
            f"- 日期：{record['created_at']}",
            "",
            "## 评审清单",
            "",
            f"- 标题：{title}",
            f"- 背景：{background}",
            f"- 风险：{risk}",
            f"- 负责人：{owner}",
            f"- 评审人：{reviewers}",
            f"- 截止日期：{due_date}",
            f"- 评审状态：{'已完成' if follow_ups and not pending_follow_ups else '待跟进'}",
            "",
            "### 未完成跟进事项",
            "",
        ]
        if not pending_follow_ups:
            lines.append("- （暂无未完成跟进事项）")
        else:
            for follow_up in pending_follow_ups:
                pending_risk = follow_up.get("risk") or "（未填写风险）"
                pending_owner = follow_up.get("owner") or "（未指定负责人）"
                pending_reviewers = follow_up.get("reviewers") or "（未指定评审人）"
                pending_due_date = follow_up.get("due_date") or "（未设置截止日期）"
                lines.extend(
                    [
                        "- [ ] 完成评审跟进",
                        f"  - 风险：{pending_risk}",
                        f"  - 负责人：{pending_owner}",
                        f"  - 评审人：{pending_reviewers}",
                        f"  - 截止日期：{pending_due_date}",
                    ]
                )
        lines.extend(
            [
                "",
                "## 维度比较",
            ]
        )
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
        lines.extend(["", "## 结论", "", record["conclusion"], "", "## 补充理由", "", rationale, ""])
        return "\n".join(lines)

    @staticmethod
    def _follow_up_items(value: Any) -> list[dict[str, Any]]:
        if isinstance(value, dict):
            return [value]
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        return []

    @staticmethod
    def _markdown_content(value: Any) -> str:
        if isinstance(value, (list, tuple)):
            items = [str(item) for item in value]
            return "\n".join(f"- {item}" for item in items) if items else "- （无相关内容）"
        return f"- {value}" if value else "- （无相关内容）"
