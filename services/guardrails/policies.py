"""Policy and Finding dataclasses + YAML loader.

The `Finding` shape mirrors `services/judges/base.py::Finding` so existing
audit pipelines can ingest guardrails output without translation.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

Tier = Literal["critical", "important", "suggestion"]
Action = Literal["block", "redact", "warn", "log"]


@dataclass
class Finding:
    """Compatible with services/judges/base.py::Finding."""
    rule_id: str
    tier: Tier
    issue: str
    fix: str
    evidence: str | None = None
    location: str | None = None


@dataclass
class Rule:
    rule_id: str
    layer: Literal["redactor", "detector"]
    name: str                       # e.g. "pii.email" or "detector.prompt_injection"
    action: Action
    tier: Tier
    enabled: bool = True
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class RuleSet:
    name: str
    version: str
    rules: list[Rule]

    def enabled(self) -> list[Rule]:
        return [r for r in self.rules if r.enabled]


@dataclass
class Policy:
    """A complete guardrails configuration."""
    ruleset: RuleSet
    fail_closed: bool = True        # block on any critical finding
    audit_log_path: str | None = None


def load_policy(path: str | Path) -> Policy:
    """Load a Policy from YAML. Schema documented in examples/guardrails/example_policy.yml."""
    data = yaml.safe_load(Path(path).read_text())
    rs = data["ruleset"]
    rules = [Rule(**r) for r in rs["rules"]]
    ruleset = RuleSet(name=rs["name"], version=rs["version"], rules=rules)
    return Policy(
        ruleset=ruleset,
        fail_closed=data.get("fail_closed", True),
        audit_log_path=data.get("audit_log_path"),
    )
