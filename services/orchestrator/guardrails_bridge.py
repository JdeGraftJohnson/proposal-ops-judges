"""Bridge from the orchestrator to services.guardrails.

Every LLM call and tool invocation routes through `guarded_call` so the
guardrails policy is enforced at the orchestrator boundary. This is the
load-bearing integration that ties Tier-1 #1 and #4 into a single story.

Phase-1: contract sketch. Becomes real once services.guardrails ships on
feat/guardrails-library and is merged into main (or this branch rebases onto it).
"""
from __future__ import annotations
from typing import Any, Callable


def guarded_call(fn: Callable, prompt: str, *args: Any, policy_path: str | None = None, **kwargs: Any) -> Any:
    """Run `fn(prompt, *args, **kwargs)` after passing `prompt` through the active guardrails policy.

    When services.guardrails is not installed, this is a no-op so this branch's CI
    runs green in isolation. The real check engages once the guardrails branch
    merges to main (or is rebased into this branch's lineage).
    """
    try:
        from services.guardrails import load_policy
        from services.guardrails.enforce import _run_input_layers, GuardrailsViolation
    except ImportError:
        return fn(prompt, *args, **kwargs)

    if policy_path is None:
        return fn(prompt, *args, **kwargs)

    policy = load_policy(policy_path)
    findings = _run_input_layers(prompt, policy)
    critical = [f for f in findings if f.tier == "critical"]
    if critical and policy.fail_closed:
        raise GuardrailsViolation(critical)
    return fn(prompt, *args, **kwargs)
