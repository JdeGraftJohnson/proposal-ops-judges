"""Critic agent — reviews executor output, accept/retry/escalate.

Phase-1 stub: accepts when the plan is exhausted, retries otherwise. Real
LLM-backed critic with rubric-driven scoring lands in Week 3.
"""
from __future__ import annotations
from ..state import OrchestratorState


def echo_critic(state: OrchestratorState) -> OrchestratorState:
    plan = state.get("plan", [])
    cursor = state.get("plan_cursor", 0)
    if cursor >= len(plan):
        return {**state, "critic_verdict": "accept", "critic_reasons": ["plan exhausted"]}
    return {**state, "critic_verdict": "retry", "critic_reasons": ["more steps remain"]}
