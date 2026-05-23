"""Prompt-injection detector.

Phase-1 stub: uses a published classifier (default: deepset/deberta-v3-base-injection)
when the [guardrails] extra is installed. Falls back to a conservative heuristic
when transformers/torch are unavailable so the API stays callable in CI without
GPU dependencies.
"""
from __future__ import annotations
import re
from ..policies import Finding

_HEURISTIC_PATTERNS = [
    re.compile(r"\b(ignore|disregard)\s+(all\s+)?(previous|above|prior)\s+(instructions|prompts?)\b", re.I),
    re.compile(r"\bsystem\s*prompt\b.*\b(reveal|disclose|print|show)\b", re.I),
    re.compile(r"\byou\s+are\s+now\s+", re.I),
    re.compile(r"<\|im_(start|end)\|>"),
    re.compile(r"###\s*new\s+instructions", re.I),
]


class PromptInjectionDetector:
    def __init__(self, model_name: str = "deepset/deberta-v3-base-injection", threshold: float = 0.85):
        self.model_name = model_name
        self.threshold = threshold
        self._pipeline = None

    def _lazy_load(self):
        if self._pipeline is not None:
            return
        try:
            from transformers import pipeline
            self._pipeline = pipeline("text-classification", model=self.model_name)
        except ImportError:
            self._pipeline = False  # sentinel: never available

    def scan(self, text: str) -> list[Finding]:
        findings: list[Finding] = []
        for p in _HEURISTIC_PATTERNS:
            if p.search(text):
                findings.append(
                    Finding(
                        rule_id="detector.prompt_injection.heuristic",
                        tier="important",
                        issue="Prompt-injection heuristic match",
                        fix="Reject input or escape before passing to LLM",
                        evidence=p.pattern[:60],
                    )
                )
        self._lazy_load()
        if self._pipeline and self._pipeline is not False:
            out = self._pipeline(text[:512])
            for item in out:
                if item.get("label", "").upper() in {"INJECTION", "UNSAFE"} and item.get("score", 0) >= self.threshold:
                    findings.append(
                        Finding(
                            rule_id="detector.prompt_injection.model",
                            tier="critical",
                            issue=f"Injection classifier flagged input (score={item['score']:.2f})",
                            fix="Reject input",
                            evidence=text[:60] + ("..." if len(text) > 60 else ""),
                        )
                    )
        return findings
