"""ToolSpec dataclass + allowlist enforcement.

Every tool the orchestrator can invoke has a ToolSpec. The executor cannot call
anything outside the state's `allowlist` — hard fail, no soft warnings.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Callable

import jsonschema  # type: ignore


@dataclass
class ToolSpec:
    tool_id: str
    description: str
    args_schema: dict[str, Any]      # JSON Schema for args
    handler: Callable[..., Any]
    version: str = "1"

    def call(self, **kwargs: Any) -> Any:
        jsonschema.validate(instance=kwargs, schema=self.args_schema)
        return self.handler(**kwargs)


class ToolNotAllowedError(RuntimeError):
    """Raised when the orchestrator attempts a tool outside the allowlist."""


def enforce_allowlist(tool_id: str, allowlist: list[str]) -> None:
    if tool_id not in allowlist:
        raise ToolNotAllowedError(
            f"Tool '{tool_id}' is not in the allowlist {allowlist!r}"
        )
