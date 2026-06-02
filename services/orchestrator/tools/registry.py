"""Registered ToolSpecs with version pinning.

Phase 1: registers the three built-in safe tools (file_read, web_fetch, judge_run).
Full registry + dynamic loading lands in Week 3-4 of the build plan.
"""
from __future__ import annotations
from .base import ToolSpec
from .builtins import file_read, web_fetch, judge_run


REGISTRY: dict[str, ToolSpec] = {
    file_read.spec.tool_id: file_read.spec,
    web_fetch.spec.tool_id: web_fetch.spec,
    judge_run.spec.tool_id: judge_run.spec,
}


def get(tool_id: str) -> ToolSpec:
    if tool_id not in REGISTRY:
        raise KeyError(f"Tool '{tool_id}' is not registered")
    return REGISTRY[tool_id]


def list_tools() -> list[str]:
    return sorted(REGISTRY.keys())
