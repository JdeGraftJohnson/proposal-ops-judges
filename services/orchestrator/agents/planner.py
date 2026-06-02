"""Planner agent — decomposes task → ordered subgoals.

Phase-1 stub: returns a single-step plan that echoes the task. Real LLM-backed
planner lands in Week 2 of the build plan.
"""
from __future__ import annotations
from ..state import OrchestratorState


def echo_planner(state: OrchestratorState) -> OrchestratorState:
    task = state.get("task", "")
    plan = state.get("plan") or [f"single step: {task}"]
    return {**state, "plan": plan, "plan_cursor": 0}
