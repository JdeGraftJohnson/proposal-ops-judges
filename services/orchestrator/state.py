"""OrchestratorState — LangGraph TypedDict that flows between planner/executor/critic.

Designed to be deterministically replayable: every field is JSON-serializable.
"""
from __future__ import annotations
from typing import Any, Literal, TypedDict


Role = Literal["user", "planner", "executor", "critic", "system", "tool"]
CriticVerdict = Literal["accept", "retry", "escalate"]


class Message(TypedDict, total=False):
    role: Role
    content: str
    metadata: dict[str, Any]


class ToolCall(TypedDict, total=False):
    tool_id: str
    args: dict[str, Any]
    output: Any
    duration_ms: int
    status: Literal["ok", "error", "blocked"]
    error: str | None


class HITLRequest(TypedDict, total=False):
    request_id: str
    reason: str
    payload: dict[str, Any]
    status: Literal["pending", "approved", "rejected"]
    resolved_at: str | None


class OrchestratorState(TypedDict, total=False):
    # Identity / replay
    run_id: str
    started_at: str

    # Conversation
    task: str
    messages: list[Message]

    # Planning
    plan: list[str]
    plan_cursor: int

    # Execution
    tool_log: list[ToolCall]
    last_executor_output: str | None

    # Critique
    critic_verdict: CriticVerdict | None
    critic_reasons: list[str]
    iteration: int
    max_iterations: int

    # HITL
    hitl_queue: list[HITLRequest]
    paused: bool

    # Configuration
    allowlist: list[str]
    policy_path: str | None
