# Guardrails — preventive LLM safety

> **Status:** skeleton scaffolded (Phase 1A). Full 5-week build-out tracked in the feature PR.

Three composable layers, all emitting the same `Finding` shape as the existing judges:

| Layer | Purpose | Phase-1 modules |
|---|---|---|
| `redactors/` | Strip PII / PHI / secrets **before** the prompt hits a provider | `pii.py` (regex + optional presidio) |
| `detectors/` | Flag prompt-injection, jailbreak, toxicity, output-policy | `prompt_injection.py` (heuristic + classifier) |
| `enforce.py` | `@guard(policy)` decorator + provider-wrapping + FastAPI proxy | decorator skeleton |

## Install

```bash
pip install -e ".[guardrails]"
```

## Quick start

```python
from services.guardrails import load_policy
from services.guardrails.enforce import guard

policy = load_policy("examples/guardrails/example_policy.yml")

@guard(policy)
def ask(prompt: str) -> str:
    # your provider call goes here
    return openai_call(prompt)
```

Inputs hitting `pii.ssn` or a critical injection signal raise `GuardrailsViolation`. Everything else logs and continues.

## Roadmap

See `CHANGELOG.md` under `[Unreleased]` and the open feature PR for the 5-week build plan.
