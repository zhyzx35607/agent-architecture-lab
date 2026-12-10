"""Helpers for restarting a Workflow Canvas run at a failed step."""

from copy import deepcopy

from agent_architecture_lab.workflow_canvas.engine import topological_order, validate_workflow


def prepare_step_retry_checkpoint(workflow, outputs, step, input_overrides=None):
    """Build a checkpoint that preserves completed predecessors and restarts ``step``.

    ``input_overrides`` is the complete, editable input mapping shown for that step
    in the failed run. Values absent from it are intentionally absent on retry.
    """
    validate_workflow(workflow)
    if not isinstance(outputs, dict):
        raise ValueError("Workflow outputs must be a mapping")
    if input_overrides is not None and not isinstance(input_overrides, dict):
        raise ValueError("Retry step inputs must be a mapping")

    order = topological_order(workflow)
    if step not in order:
        raise ValueError("Retry step does not exist in this workflow")

    predecessors = set(order[:order.index(step)])
    return {
        "step": step,
        "outputs": {key: deepcopy(value) for key, value in outputs.items() if key in predecessors},
        "retry": True,
        "step_inputs": deepcopy(input_overrides or {}),
    }


__all__ = ["prepare_step_retry_checkpoint"]
