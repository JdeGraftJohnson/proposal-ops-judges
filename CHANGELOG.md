# Changelog

All notable changes follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `pyproject.toml` with `[guardrails]` and `[orchestrator]` optional extras.
- `CHANGELOG.md` and `CODEOWNERS`.
- Paths-filtered CI workflows for the upcoming guardrails and orchestrator packages.

## [0.4.0] — 2026-05-23

### Added
- Frozen baseline of the 21-evaluator audit pipeline: 11 deterministic Python judges, 5 LLM-as-judge graders, 5 paired LLM auditors.
- Composite scorecard with severity-banded `AUDIT.md` output.
- Sanitized example run under `examples/state_local_gov_it_services/`.
