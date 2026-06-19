"""Inline PII redactor.

Wraps the regex layer from `services/redact_pii.py` (no edits to that file —
this package is additive). Adds presidio-backed name/location detection when
the [guardrails] extra is installed.
"""
from __future__ import annotations
from typing import Optional

from services import redact_pii as _legacy  # production regex library
from ..policies import Finding


class PIIRedactor:
    """Detect + redact PII in-place. Emits Findings for downstream auditing."""

    def __init__(self, use_presidio: bool = False):
        self.use_presidio = use_presidio
        self._analyzer: Optional[object] = None
        if use_presidio:
            try:
                from presidio_analyzer import AnalyzerEngine
                self._analyzer = AnalyzerEngine()
            except ImportError:
                # fall back silently to regex-only if extra is not installed
                self.use_presidio = False

    def scan(self, text: str) -> list[Finding]:
        findings: list[Finding] = []
        # Use legacy regex library for the structured patterns we already trust
        redacted, hits = _legacy.redact_text(text)  # returns (redacted_str, [(kind, match), ...])
        for kind, match in hits:
            findings.append(
                Finding(
                    rule_id=f"pii.{kind}",
                    tier="critical" if kind in {"ssn", "dob"} else "important",
                    issue=f"PII detected: {kind}",
                    fix=f"Redact: {match[:4]}*** (length {len(match)})",
                    evidence=match[:4] + "***",
                )
            )
        if self.use_presidio and self._analyzer is not None:
            results = self._analyzer.analyze(text=text, language="en")
            for r in results:
                if r.entity_type in {"EMAIL_ADDRESS", "PHONE_NUMBER", "US_SSN"}:
                    continue  # already covered by regex layer
                findings.append(
                    Finding(
                        rule_id=f"pii.presidio.{r.entity_type.lower()}",
                        tier="important",
                        issue=f"PII detected by presidio: {r.entity_type}",
                        fix="Redact span",
                        evidence=text[r.start : r.end][:30],
                        location=f"{r.start}-{r.end}",
                    )
                )
        return findings

    def redact(self, text: str) -> tuple[str, list[Finding]]:
        """Return (redacted_text, findings). Regex layer redacts in place."""
        redacted, _ = _legacy.redact_text(text)
        findings = self.scan(text)
        return redacted, findings
