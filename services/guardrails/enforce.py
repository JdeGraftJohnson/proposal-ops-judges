"""@guard decorator and provider-wrapping helpers.

Phase-1 contract sketch — full implementation lands in Week 4 of the build plan.
"""
from __future__ import annotations
import functools
from typing import Any, Callable, Iterable

from .policies import Finding, Policy
from .redactors.pii import PIIRedactor
from .detectors.prompt_injection import PromptInjectionDetector


class GuardrailsViolation(Exception):
    """Raised when fail-closed policy hits a critical Finding."""

    def __init__(self, findings: list[Finding]):
        self.findings = findings
        super().__init__(
            f"{len(findings)} critical finding(s): "
            + ", ".join(f.rule_id for f in findings)
        )


def _run_input_layers(text: str, policy: Policy) -> list[Finding]:
    findings: list[Finding] = []
    for rule in policy.ruleset.enabled():
        if rule.name == "pii.email" or rule.name.startswith("pii."):
            findings.extend(PIIRedactor().scan(text))
        elif rule.name == "detector.prompt_injection":
            findings.extend(PromptInjectionDetector(**rule.options).scan(text))
    return findings


def guard(policy: Policy) -> Callable:
    """Decorator: wrap a function that takes text → LLM call.

    Usage:
        @guard(load_policy("examples/guardrails/example_policy.yml"))
        def ask(prompt: str) -> str: ...
    """

    def decorator(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(prompt: str, *args: Any, **kwargs: Any):
            findings = _run_input_layers(prompt, policy)
            critical = [f for f in findings if f.tier == "critical"]
            if critical and policy.fail_closed:
                raise GuardrailsViolation(critical)
            return fn(prompt, *args, **kwargs)
        return wrapper
    return decorator
