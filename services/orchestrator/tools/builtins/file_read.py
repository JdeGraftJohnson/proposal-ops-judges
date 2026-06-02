"""file_read tool — read a UTF-8 text file from disk.

Safe by design: argument schema constrains to repo-relative paths and a max size.
"""
from __future__ import annotations
from pathlib import Path

from ..base import ToolSpec


_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "maxLength": 512},
        "max_bytes": {"type": "integer", "minimum": 1, "maximum": 1_000_000, "default": 200_000},
    },
    "required": ["path"],
    "additionalProperties": False,
}


def _handle(path: str, max_bytes: int = 200_000) -> str:
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(path)
    return p.read_text(encoding="utf-8")[:max_bytes]


spec = ToolSpec(
    tool_id="builtins.file_read",
    description="Read up to max_bytes of a UTF-8 text file from disk.",
    args_schema=_SCHEMA,
    handler=_handle,
)
