# proposal-ops-judges

Multi-judge evaluation pipeline for government proposals. Pairs deterministic Python judges with LLM judges and paired auditors that re-inspect each finding for false positives, then merges everything into an `AUDIT.md` and a composite scorecard.

Extracted from a larger `proposal-ops` system used to draft Cyfi Security RFP responses. This repo is the **scoring layer only** — the renderer, knowledge base, and Claude Code skill that orchestrate end-to-end drafting live in the closed-source parent system.

---

## What's here

```
services/
  judges/
    base.py                       JudgeResult dataclass + shared loaders
    audit_runner.py               --plan / --merge / --run-all entry points
    auto_fix.py                   non-invasive remediation
    auto_pipeline.py              full triage → audit pipeline
    run_all.py                    deterministic-only run
    section_length.py             per-section sentence/word/heading checks
    named_personnel.py            key-personnel presence + RFP role mapping
    pricing_math.py               GSA midpoint + per-row arithmetic
    formatting_alignment.py       paragraph alignment / indent / spacing
    styling.py                    page geometry, fonts, brand color, headings
    compliance_coverage.py        scope keyword + must-cover coverage
    past_perf_coverage.py         past-perf YAML provenance + fabrication
    pii_leak.py                   PII detection in DOCX + YAML
    unresolved_tokens.py          [[TODO_*]] sentinel hunter
    prose_style.py                emoji / em-dash / boilerplate flags
    onedrive_topology_drift.py    KB folder-structure drift detector
    auditors/                     paired-auditor harness (LLM-driven)
  redact_pii.py                   PII stripper used by ingestion + judges

config/client_profiles/
  example_client.yml              schema reference; replace before use

examples/state_local_gov_it_services/
  rfp_summary.json                fictional RFP metadata (sanitized)
  compliance_matrix.json          parsed criteria + requirements
  audit_plan.json                 auditor schedule + parallel waves
  scorecard.json                  per-judge dim_scores + weighted totals
  audit.md                        merged orchestrator output (12 findings)
  composite_scorecard.{json,md}   final bid-readiness verdict
  findings/                       per-auditor XML (real format)
  technical_preview.json          section sentence counts
  pricing_preview.json            pricing judge headline only

tests/                            pytest unit tests for the deterministic judges
```

---

## Quick look at the output

```
$ cat examples/state_local_gov_it_services/composite_scorecard.md
# Composite Scorecard — state_local_gov_it_services
Pre-audit composite: **3.70 / 5**
Post-audit composite: **3.70 / 5**  (Strong; tighten)

| Judge | Pre-audit | Δ | Post-audit | Verdict |
|---|---|---|---|---|
| `pii_leak`             | 5.00 | 0.00 | 5.00 | Submit as-is |
| `unresolved_tokens`    | 5.00 | 0.00 | 5.00 | Submit as-is |
| `styling`              | 4.80 | 0.00 | 4.80 | Submit as-is |
| `formatting_alignment` | 4.55 | +0.05 | 4.60 | Submit as-is |
| `section_length`       | 4.20 | -0.20 | 4.00 | Submit as-is |
| `compliance_coverage`  | 5.00 | 0.00 | 5.00 | Submit as-is |
| `pricing_math`         | 3.70 | 0.00 | 3.70 | Strong; tighten |
| `past_perf_coverage`   | 5.00 | 0.00 | 5.00 | Submit as-is |
| `named_personnel`      | 0.00 | —    | 0.00 | not_implemented |
```

A live walkthrough of the same run (with the stage-by-stage stepper) is at <https://johndegraft.app/projects/proposal-intelligence>.

---

## Design

Every deterministic judge exports `score(rfp_id: str) -> JudgeResult`. `JudgeResult` is a flat dataclass — `judge_id`, `dim_scores` (per-dimension 0–5), `weighted_total`, `verdict`, `findings`, `notes`. The orchestrator and the audit planner both consume the same shape, so adding a judge is one new file + one registry entry.

Three judge families:

| Family | Where | Cost | Speed |
|---|---|---|---|
| Deterministic | Python only (PII, tokens, section length, pricing math, formatting, styling, coverage, past-perf provenance) | $0 | fast |
| LLM | Claude via the Anthropic SDK (technical, executive summary, pricing narrative, past-perf relevance, WMBE narrative, compliance review) | per-call | medium |
| Paired auditors | LLM, second-pass — re-read flagged findings and dismiss/confirm/escalate | per-call | medium |

The audit planner (`audit_runner.py --plan`) reads the deterministic scorecard, prioritizes auditors against judges with low scores or many findings, and groups them into parallel waves. The orchestrator (`audit_runner.py --merge`) consumes auditor XML and emits a single `AUDIT.md` + the composite scorecard.

---

## Run

The judges are designed to operate on a `proposal-ops` data layout that this repo does **not** ship — it only ships the scoring code plus a sanitized example output. To actually run end-to-end you need:

1. `data/past_performance/*.yml` — your case-study library
2. `data/win_themes.yml`, `data/pricing_patterns/*.yml`, `data/boilerplate/*.txt`
3. `data/rfp_structures/<rfp_id>.yml` — one per RFP
4. `config/client_profiles/<your_client>.yml` — start from `example_client.yml`
5. `out/<rfp_id>/Technical_Proposal.docx` + `Pricing_Proposal.docx` — rendered drafts
6. `out/<rfp_id>/compliance_matrix.json` — parsed RFP

Then:

```bash
pip install -r requirements.txt
python -m services.judges.run_all <rfp_id>              # deterministic only
python -m services.judges.audit_runner --plan <rfp_id>  # write audit_plan.json
python -m services.judges.audit_runner --merge <rfp_id> # merge auditor XMLs
```

If you only want the deterministic surface, the LLM judges and auditors are isolated under `services/judges/auditors/` and can be skipped.

---

## License

MIT.
