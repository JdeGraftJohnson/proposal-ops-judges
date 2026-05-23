"""Human-in-the-loop approval gates.

Persists pending requests to disk so the orchestrator can pause, exit, and
resume from where it stopped.

Phase-1: file-backed JSON queue. Real REST/SSE wiring lands in Week 5-6.
"""
from __future__ import annotations
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .state import HITLRequest, OrchestratorState


def _default_queue_path() -> Path:
    return Path.cwd() / ".orchestrator" / "hitl_queue.json"


def _load(path: Path) -> list[HITLRequest]:
    if not path.exists():
        return []
    return json.loads(path.read_text())


def _save(path: Path, queue: list[HITLRequest]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(queue, indent=2))


def request_approval(state: OrchestratorState, reason: str, payload: dict, queue_path: Path | None = None) -> OrchestratorState:
    qpath = queue_path or _default_queue_path()
    queue = _load(qpath)
    req: HITLRequest = {
        "request_id": uuid.uuid4().hex[:12],
        "reason": reason,
        "payload": payload,
        "status": "pending",
        "resolved_at": None,
    }
    queue.append(req)
    _save(qpath, queue)
    return {**state, "paused": True, "hitl_queue": queue}


def resolve(request_id: str, status: str, queue_path: Path | None = None) -> HITLRequest:
    assert status in {"approved", "rejected"}, status
    qpath = queue_path or _default_queue_path()
    queue = _load(qpath)
    for req in queue:
        if req["request_id"] == request_id:
            req["status"] = status
            req["resolved_at"] = datetime.now(timezone.utc).isoformat()
            _save(qpath, queue)
            return req
    raise KeyError(request_id)
