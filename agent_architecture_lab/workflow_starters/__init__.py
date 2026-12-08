"""Ready-to-run workflow canvas starters and their input examples."""

from pathlib import Path

import yaml

from agent_architecture_lab.workflow_canvas import validate_workflow

_STARTERS = Path(__file__).with_name("starters")


def list_starters():
    """Return Chinese starter descriptions with fresh, validated canvas graphs."""
    starters = []
    for path in sorted(_STARTERS.glob("*.yaml")):
        with path.open(encoding="utf-8") as stream:
            entry = yaml.safe_load(stream)
        workflow = validate_workflow(entry["workflow"])
        starters.append({
            "id": entry["id"],
            "title": entry["title"],
            "description": entry["description"],
            "workflow": workflow,
            "inputs": entry["inputs"],
        })
    return starters


__all__ = ["list_starters"]
