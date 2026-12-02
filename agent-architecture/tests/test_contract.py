import json
import subprocess
import sys
from pathlib import Path

from agent_architecture.compatibility import compare_schemas
from agent_architecture.validator import validate_envelope

ROOT = Path(__file__).parents[1]


def valid_envelope():
    return {
        "schema_version": "1.0", "task_id": "child-2", "parent_task_id": "parent-1",
        "from_agent": "planner", "to_agent": "worker", "state": "in_progress",
        "previous_state": "ready", "objective": "Inspect the implementation",
        "evidence": [{"kind": "file", "uri": "src/module.py", "description": "Relevant implementation"}],
        "unresolved_assumptions": [], "unresolved_risks": ["Dependency behavior is unverified"],
        "budget": {"tokens": 1000, "tool_calls": 8, "wall_time_seconds": 120},
        "budget_used": {"tokens": 120, "tool_calls": 1, "wall_time_seconds": 4},
    }


def test_semantics_cover_evidence_transition_parent_and_budget():
    assert validate_envelope(valid_envelope()) == []
    envelope = valid_envelope()
    envelope["evidence"] = []
    envelope["previous_state"] = "completed"
    envelope["parent_task_id"] = envelope["task_id"]
    envelope["budget_used"]["tokens"] = 1001
    codes = {item.code for item in validate_envelope(envelope)}
    assert {"required_evidence", "transition", "parent_link", "budget_exceeded"} <= codes


def test_schema_comparison_distinguishes_additive_and_breaking_changes():
    old = {"required": ["state"], "properties": {"state": {"enum": ["ready", "done"]}}}
    new = {"required": ["state", "trace"], "properties": {"state": {"enum": ["ready"]}, "trace": {"type": "string"}}}
    diagnostics = compare_schemas(old, new)
    assert {item.code for item in diagnostics} == {"breaking_required", "breaking_enum", "additive_field"}


def test_cli_outputs_stable_json_and_nonzero_for_invalid_input(tmp_path):
    valid = tmp_path / "valid.json"
    valid.write_text(json.dumps(valid_envelope()), encoding="utf-8")
    command = [sys.executable, "-m", "agent_architecture", "validate", str(valid)]
    result = subprocess.run(command, cwd=ROOT.parent, capture_output=True, text=True)
    assert result.returncode == 0
    assert result.stdout == '{"diagnostics":[],"ok":true}\n'
    invalid_data = valid_envelope()
    invalid_data["evidence"] = []
    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps(invalid_data), encoding="utf-8")
    failure = subprocess.run([*command[:4], str(invalid)], cwd=ROOT.parent, capture_output=True, text=True)
    assert failure.returncode == 2
    assert '"code":"required_evidence"' in failure.stdout


def test_cli_reports_transition_and_schema_breaking_changes(tmp_path):
    invalid_data = valid_envelope()
    invalid_data["previous_state"] = "completed"
    envelope_path = tmp_path / "transition.json"
    envelope_path.write_text(json.dumps(invalid_data), encoding="utf-8")
    transition = subprocess.run(
        [sys.executable, "-m", "agent_architecture", "validate", str(envelope_path)],
        cwd=ROOT.parent, capture_output=True, text=True,
    )
    assert transition.returncode == 2
    assert '"code":"transition"' in transition.stdout

    old_schema = ROOT / "schema-v1.0.json"
    new_schema = ROOT / "schema-v1.1.json"
    comparison = subprocess.run(
        [sys.executable, "-m", "agent_architecture", "compare", str(old_schema), str(new_schema)],
        cwd=ROOT.parent, capture_output=True, text=True,
    )
    assert comparison.returncode == 2
    assert '"code":"breaking_enum"' in comparison.stdout
    assert '"code":"additive_field"' in comparison.stdout
