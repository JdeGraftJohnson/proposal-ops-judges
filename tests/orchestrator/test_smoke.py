"""Smoke tests for orchestrator skeleton.

These run on vanilla CI (no langgraph required) by using the build_graph_dryrun
fallback. Real LangGraph integration tests land in Week 1 alongside the
sqlite checkpointer test.
"""
import json
from pathlib import Path

from services.orchestrator import OrchestratorState
from services.orchestrator.graph import build_graph_dryrun
from services.orchestrator.agents import echo_planner, echo_executor, echo_critic
from services.orchestrator.tools import enforce_allowlist, ToolNotAllowedError
from services.orchestrator.tools import registry
from services.orchestrator.hitl import request_approval, resolve


def test_package_import():
    import services.orchestrator as o
    assert o.__version__.startswith("0.")


def test_dryrun_planner_executor_critic_loop():
    run = build_graph_dryrun(echo_planner, echo_executor, echo_critic)
    initial: OrchestratorState = {"task": "say hello", "max_iterations": 3}
    final = run(initial)
    assert final["critic_verdict"] == "accept"
    assert final["last_executor_output"].startswith("executed: ")


def test_allowlist_enforced():
    enforce_allowlist("builtins.file_read", ["builtins.file_read"])  # ok
    try:
        enforce_allowlist("builtins.shell_exec", ["builtins.file_read"])
    except ToolNotAllowedError:
        return
    raise AssertionError("expected ToolNotAllowedError for non-allowlisted tool")


def test_registry_lists_builtins():
    ids = registry.list_tools()
    assert "builtins.file_read" in ids
    assert "builtins.judge_run" in ids
    assert "builtins.web_fetch" in ids


def test_hitl_pause_and_resume(tmp_path: Path):
    qpath = tmp_path / "queue.json"
    state = request_approval({"task": "x"}, reason="test", payload={"x": 1}, queue_path=qpath)
    assert state["paused"] is True
    assert len(state["hitl_queue"]) == 1
    req_id = state["hitl_queue"][0]["request_id"]
    resolved = resolve(req_id, "approved", queue_path=qpath)
    assert resolved["status"] == "approved"
    queue = json.loads(qpath.read_text())
    assert queue[0]["status"] == "approved"
