# Orchestrator — multi-agent planner / executor / critic

> **Status:** skeleton scaffolded (Phase 1B). Full 6-week build-out tracked in the feature PR.

LangGraph-backed planner → executor → critic loop, with tool-use allowlist,
HITL approval gates, and deterministic replay. Every LLM and tool call routes
through `guardrails_bridge.py` so the safety story is enforced at the
orchestrator boundary — this is what ties Tier-1 #1 (orchestrator) and
#4 (guardrails) into a single defensible portfolio narrative.

## Install

```bash
pip install -e ".[orchestrator]"
```

## Quick start (dry-run, no LangGraph required)

```python
from services.orchestrator.graph import build_graph_dryrun
from services.orchestrator.agents import echo_planner, echo_executor, echo_critic

run = build_graph_dryrun(echo_planner, echo_executor, echo_critic)
final = run({"task": "say hello", "max_iterations": 3})
print(final["critic_verdict"])  # 'accept'
```

## Architecture

| Module | Purpose |
|---|---|
| `state.py` | `OrchestratorState` TypedDict — JSON-serializable for replay |
| `graph.py` | LangGraph StateGraph + pure-Python `build_graph_dryrun` fallback |
| `agents/{planner,executor,critic}.py` | Phase-1 echo stubs; LLM-backed agents land Weeks 2-3 |
| `tools/base.py` + `registry.py` | ToolSpec dataclass + allowlist enforcement |
| `tools/builtins/{file_read,web_fetch,judge_run}.py` | Minimum safe tool set |
| `guardrails_bridge.py` | Routes every LLM/tool call through services.guardrails when installed |
| `hitl.py` | File-backed approval queue; pause/resume across process boundaries |

## Roadmap

See `CHANGELOG.md` under `[Unreleased]` and the open feature PR for the 6-week build plan.
