"""proposal-ops-judges guardrails — preventive LLM safety library.

Three layers, all composable, each emitting the same `Finding` shape used by
the existing judges so an orchestrator or audit pipeline can ingest them:

    redactors  — strip PII/PHI/secrets BEFORE prompts hit a provider
    detectors  — flag prompt-injection, jailbreak, toxicity, policy-violation
    enforce    — @guard decorator + .wrap(client) + FastAPI middleware/proxy

This package is additive. None of the existing judge code, audit_runner, or
JudgeResult contract changes. Install with `pip install -e ".[guardrails]"`.
"""
from .policies import Policy, RuleSet, Finding, load_policy

__all__ = ["Policy", "RuleSet", "Finding", "load_policy"]
__version__ = "0.1.0-dev"
