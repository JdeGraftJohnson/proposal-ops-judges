"""web_fetch tool — fetch a URL and return text content.

Stub for the skeleton. Real impl uses httpx with timeout / size cap / robots respect.
"""
from __future__ import annotations
from ..base import ToolSpec

_SCHEMA = {
    "type": "object",
    "properties": {
        "url": {"type": "string", "format": "uri"},
        "timeout_s": {"type": "number", "minimum": 1, "maximum": 30, "default": 10},
    },
    "required": ["url"],
    "additionalProperties": False,
}


def _handle(url: str, timeout_s: float = 10) -> str:
    # NOTE: real implementation lands Week 2 — using httpx with size cap + content-type filter.
    raise NotImplementedError("web_fetch handler ships in Week 2 of the orchestrator build plan")


spec = ToolSpec(
    tool_id="builtins.web_fetch",
    description="Fetch the text content of a public URL.",
    args_schema=_SCHEMA,
    handler=_handle,
)
