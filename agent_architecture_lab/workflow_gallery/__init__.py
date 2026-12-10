"""Ready-to-run Workflow Studio examples for the editor gallery."""

from pathlib import Path

import yaml

_WORKFLOWS = Path(__file__).with_name("workflows")
_GALLERY = (
    {
        "id": "offline-ticket-triage",
        "title": "支持工单分类与交接",
        "purpose": "在本地判断工单类别与优先级，并生成 Markdown 交接记录。",
        "preview": "工单文本 → 本地分类与优先级判断 → Markdown 交接摘要。",
        "file": "offline-ticket-triage.yaml",
    },
    {
        "id": "project-file-briefing",
        "title": "项目文件简报",
        "purpose": "读取项目文件，调用模型整理关键变更、风险与待确认问题，并保存简报。",
        "preview": "项目文件 → 读取内容 → 模型提炼要点 → Markdown 简报。",
        "file": "project-file-briefing.yaml",
    },
    {
        "id": "customer-reply-draft",
        "title": "客户回复草稿",
        "purpose": "根据客户消息生成语气清楚、体贴的回复草稿，说明问题与下一步安排。",
        "preview": "客户消息 → 模型起草回复 → 保存待审阅的 Markdown 草稿。",
        "file": "customer-reply-draft.yaml",
    },
)


def list_workflows():
    """Return gallery descriptions alongside fresh, editable workflow mappings."""
    entries = []
    for item in _GALLERY:
        with (_WORKFLOWS / item["file"]).open(encoding="utf-8") as stream:
            workflow = yaml.safe_load(stream)
        parameters = workflow.get("parameters", {})
        required_inputs = [
            name for name, spec in parameters.items() if spec.get("required", False)
        ]
        entries.append({
            "id": item["id"],
            "title": item["title"],
            "purpose": item["purpose"],
            "required_inputs": required_inputs,
            "preview": item["preview"],
            "workflow": workflow,
        })
    return entries


__all__ = ["list_workflows"]
