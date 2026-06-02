"""LangGraph StateGraph wiring for the planner/executor/critic loop.

Phase-1 skeleton: uses LangGraph when [orchestrator] extra is installed, otherwise
exposes a pure-Python fallback `build_graph_dryrun` so unit tests run in vanilla CI.
"""
from __future__ import annotations
from typing import Callable

from .state import OrchestratorState


def build_graph(planner_fn: Callable, executor_fn: Callable, critic_fn: Callable, checkpoint_path: str | None = None):
    """Return a compiled LangGraph app. Requires the [orchestrator] extra."""
    from langgraph.graph import StateGraph, END
    from langgraph.checkpoint.sqlite import SqliteSaver

    g = StateGraph(OrchestratorState)
    g.add_node("planner", planner_fn)
    g.add_node("executor", executor_fn)
    g.add_node("critic", critic_fn)

    g.set_entry_point("planner")
    g.add_edge("planner", "executor")
    g.add_edge("executor", "critic")

    def route_after_critic(state: OrchestratorState) -> str:
        verdict = state.get("critic_verdict")
        iteration = state.get("iteration", 0)
        max_iter = state.get("max_iterations", 5)
        if verdict == "accept" or iteration >= max_iter:
            return END
        if verdict == "escalate":
            return END  # HITL pause handled inside critic
        return "executor"

    g.add_conditional_edges("critic", route_after_critic, {"executor": "executor", END: END})

    checkpointer = SqliteSaver.from_conn_string(checkpoint_path) if checkpoint_path else None
    return g.compile(checkpointer=checkpointer)


def build_graph_dryrun(planner_fn: Callable, executor_fn: Callable, critic_fn: Callable):
    """Pure-Python loop for CI (no langgraph dependency).

    Runs planner once, then executor → critic until verdict == 'accept' or max_iter.
    """
    def run(initial_state: OrchestratorState) -> OrchestratorState:
        state = dict(initial_state)
        state.setdefault("iteration", 0)
        state.setdefault("max_iterations", 5)
        state = planner_fn(state)
        while state.get("iteration", 0) < state.get("max_iterations", 5):
            state = executor_fn(state)
            state = critic_fn(state)
            state["iteration"] = state.get("iteration", 0) + 1
            if state.get("critic_verdict") in ("accept", "escalate"):
                break
        return state
    return run
