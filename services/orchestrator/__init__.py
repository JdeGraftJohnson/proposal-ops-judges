"""proposal-ops-judges orchestrator — LangGraph planner/executor/critic loop.

Multi-agent orchestrator with tool-use guardrails, HITL approval gates, and
deterministic replay. Every LLM call and tool call routes through the
`guardrails_bridge` so safety is enforced at the orchestrator boundary —
this is what ties Tier-1 #1 (orchestrator) and #4 (guardrails) into a single
defensible portfolio story.

Additive only. None of the existing judges, audit_runner, or JudgeResult
contract changes. Install with `pip install -e ".[orchestrator]"`.
"""
from .state import OrchestratorState
from .graph import build_graph

__all__ = ["OrchestratorState", "build_graph"]
__version__ = "0.1.0-dev"
