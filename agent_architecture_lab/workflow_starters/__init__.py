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
    {
        "id": "batch-ticket-triage",
        "title": "批量工单分类",
        "purpose": "按行填写多个工单，逐条判断类别、优先级和处理依据，适合集中整理待处理请求。",
        "preview": "逐项检查登录故障、账单咨询和账户资料问题，并为每条工单给出分类与优先级。",
        "required_inputs": ["tickets"],
        "input_examples": {
            "tickets": "Urgent outage：登录服务目前不可用，团队无法进入系统。\n"
            "请帮我核对上个月的 billing 重复扣款。\n"
            "如何修改 account 个人资料中的联系电话？",
        },
        "file": "batch-ticket-triage.yaml",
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
