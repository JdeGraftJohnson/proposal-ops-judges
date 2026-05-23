"""judge_run tool — invoke a registered deterministic judge over an RFP id.

Bridges the orchestrator into the existing audit pipeline without modifying
audit_runner.py. The handler calls services.judges.audit_runner.run for a single
judge_id and returns the JSON-serialized JudgeResult.
"""
from __future__ import annotations
from ..base import ToolSpec

_SCHEMA = {
    "type": "object",
    "properties": {
        "judge_id": {"type": "string"},
        "rfp_id": {"type": "string"},
    },
    "required": ["judge_id", "rfp_id"],
    "additionalProperties": False,
}


def _handle(judge_id: str, rfp_id: str) -> dict:
    # Phase 1: contract only. Wires up in Week 3 of the orchestrator build plan.
    raise NotImplementedError("judge_run handler ships in Week 3 of the orchestrator build plan")


spec = ToolSpec(
    tool_id="builtins.judge_run",
    description="Run a registered deterministic judge for one rfp_id and return the JudgeResult.",
    args_schema=_SCHEMA,
    handler=_handle,
)
