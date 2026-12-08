"""Editable workflow starters for the Workflow Canvas."""

from pathlib import Path
from copy import deepcopy

import yaml


_WORKFLOWS = Path(__file__).with_name("workflows")
_STARTERS = (
    {
        "id": "support-ticket-triage",
        "title": "支持工单分类",
        "purpose": "识别工单类别、优先级和处理原因，生成便于转交的摘要。",
        "preview": "工单分类：技术支持\n优先级：高\n可转交的工单内容摘要。",
        "required_inputs": ["text"],
        "input_examples": {
            "text": "Urgent outage：团队成员无法登录后台，今天的订单处理已经停滞。",
        },
        "file": "support-ticket-triage.yaml",
    },
    {
        "id": "expense-request-review",
        "title": "申请单预审分流",
        "purpose": "整理申请信息，并按金额阈值输出后续审批建议。",
        "preview": "申请金额超过 1000 元时提示负责人复核，其他申请进入常规审批。",
        "required_inputs": ["application.amount"],
        "input_examples": {
            "application": {
                "applicant": "林青",
                "amount": 1280,
                "purpose": "采购测试设备",
            },
        },
        "file": "expense-request-review.yaml",
    },
    {
        "id": "customer-reply-draft",
        "title": "客户回复草稿",
        "purpose": "将客户问题、称呼和下一步安排整理成一封可继续修改的回复。",
        "preview": "您好，周宁：感谢您反馈登录问题。我们将在今天 17:00 前更新处理进度。",
        "required_inputs": ["customer_name", "issue", "next_step"],
        "input_examples": {
            "customer_name": "周宁",
            "issue": "登录后页面一直显示加载中",
            "next_step": "我们将在今天 17:00 前更新处理进度。",
        },
        "file": "customer-reply-draft.yaml",
    },
)


def list_workflows():
    """Return canvas-ready templates with their input guidance."""
    entries = []
    for starter in _STARTERS:
        workflow_path = _WORKFLOWS / starter["file"]
        with workflow_path.open(encoding="utf-8") as stream:
            workflow = yaml.safe_load(stream)
        entries.append({
            "id": starter["id"],
            "title": starter["title"],
            "purpose": starter["purpose"],
            "preview": starter["preview"],
            "required_inputs": list(starter["required_inputs"]),
            "input_examples": deepcopy(starter["input_examples"]),
            "workflow": workflow,
        })
    return entries


__all__ = ["list_workflows"]
