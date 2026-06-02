"""Executor agent — executes the current subgoal; may call tools.

Phase-1 stub: marks the current plan step as executed. Real LLM-backed executor
with tool selection lands in Week 2-3.
"""
from __future__ import annotations
from ..state import OrchestratorState


def echo_executor(state: OrchestratorState) -> OrchestratorState:
    plan = state.get("plan", [])
    cursor = state.get("plan_cursor", 0)
    if cursor >= len(plan):
        return {**state, "last_executor_output": "all-steps-done"}
    output = f"executed: {plan[cursor]}"
    return {
        **state,
        "plan_cursor": cursor + 1,
        "last_executor_output": output,
    }
