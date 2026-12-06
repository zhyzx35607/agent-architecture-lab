"""Ready-to-run Workflow Studio examples for the editor gallery."""

from pathlib import Path

import yaml

_WORKFLOWS = Path(__file__).with_name("workflows")
_GALLERY = (
    {
        "id": "offline-ticket-triage",
        "title": "Triage a support ticket",
        "purpose": "Classify a support ticket locally and save a Markdown handoff.",
        "preview": "A short ticket summary with its category and priority.",
        "file": "offline-ticket-triage.yaml",
    },
    {
        "id": "project-file-briefing",
        "title": "Brief a project file",
        "purpose": "Read a project file, ask a model for a concise briefing, and save it.",
        "preview": "A summary of key changes, risks, and open questions from your file.",
        "file": "project-file-briefing.yaml",
    },
    {
        "id": "customer-reply-draft",
        "title": "Draft a customer reply",
        "purpose": "Turn a customer message into a clear, empathetic reply draft.",
        "preview": "A ready-to-review response that acknowledges the issue and gives a next step.",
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
