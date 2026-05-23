# proposal-ops-judges

**Production LLM evaluation harness — scalable-oversight pattern.**

21 evaluators run in parallel against a generated document: 11 deterministic Python judges, 5 LLM-as-judge graders (Claude), and 5 paired LLM auditors that re-inspect each deterministic finding to dismiss false positives, confirm true issues, and escalate ambiguous calls. An orchestrator merges the outputs into a severity-banded `AUDIT.md`; a weighted composite scorecard produces the final verdict.

Extracted from a larger `proposal-ops` system used to evaluate government RFP responses. This repo is the **evaluation layer only** — the renderer, knowledge base, and Claude Code skill that orchestrate end-to-end drafting live in the closed-source parent system.

A live walkthrough of one canonical run (frozen snapshot, all proprietary identifiers redacted) is at <https://johndegraft.app/projects/proposal-intelligence>.

---

## Why this design

LLM-as-judge is brittle when a single grader is the final word: it inherits the grader model's blind spots, miscalibrates on long-tail cases, and offers no obvious appeal path. The pattern here mitigates that in three ways:

1. **Deterministic judges first.** Eleven Python judges score everything that can be measured without an LLM — counts, math, regex hits, structural checks, PII detection. Cheap, fast, reproducible, and not subject to model drift.
2. **LLM judges second.** Five Claude-backed graders score the qualitative dimensions (technical narrative, executive summary, pricing rationale, past performance, inclusion plan) against a fixed rubric. Each grader sees a constrained subset of context and emits a structured `JudgeResult`.
3. **Paired LLM auditors third.** Five auditors do a second pass over the deterministic findings. Their job isn't to re-score — it's to **dismiss false positives, confirm true issues, and escalate ambiguous calls**. This is the scalable-oversight piece: the deterministic judge can run anywhere, but the auditor catches its blind spots.

The composite scorecard is a weighted sum across all 21 evaluators with explicit threshold bands (`Submit as-is` · `Strong; tighten` · `Re-work`) so the verdict is auditable rather than vibes-based.

---

## Repo layout

```
services/
  judges/
    base.py                       JudgeResult dataclass + shared loaders
    audit_runner.py               --plan / --merge / --run-all entry points
    auto_fix.py                   non-invasive remediation
    auto_pipeline.py              full triage → audit pipeline
    run_all.py                    deterministic-only run
    # deterministic judges (11)
    pii_leak.py                   PII detection in DOCX + YAML
    unresolved_tokens.py          [[TODO_*]] sentinel hunter
    section_length.py             per-section sentence / word / heading checks
    named_personnel.py            key-personnel presence + RFP role mapping
    pricing_math.py               GSA midpoint + per-row arithmetic
    formatting_alignment.py       paragraph alignment / indent / spacing
    styling.py                    page geometry, fonts, brand color, headings
    compliance_coverage.py        scope keyword + must-cover coverage
    past_perf_coverage.py         past-perf YAML provenance + fabrication
    prose_style.py                emoji / em-dash / boilerplate flags
    onedrive_topology_drift.py    KB folder-structure drift detector
    # paired-auditor harness
    auditors/                     LLM-driven re-inspection of deterministic findings
  redact_pii.py                   PII stripper used by ingestion + judges

config/client_profiles/
  example_client.yml              schema reference; replace before use

examples/state_local_gov_it_services/
  rfp_summary.json                example RFP metadata (sanitized)
  compliance_matrix.json          parsed criteria + requirements
  audit_plan.json                 auditor schedule + parallel waves
  scorecard.json                  per-judge dim_scores + weighted totals
  audit.md                        merged orchestrator output
  composite_scorecard.{json,md}   final verdict
  findings/                       per-auditor XML (real format)
  technical_preview.json          section sentence counts
  pricing_preview.json            pricing judge headline only

tests/                            pytest unit tests for the deterministic judges
```

---

## Concrete output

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

The `Δ` column is the auditor's contribution: `section_length` lost 0.20 after the auditor confirmed two important findings the Python judge had marked as low-tier; `formatting_alignment` gained 0.05 after the auditor dismissed a false-positive (theme-inherited spacing flagged as missing).

---

## JudgeResult contract

Every deterministic judge exports `score(rfp_id: str) -> JudgeResult`. The orchestrator and the audit planner both consume the same shape — adding a judge is one new file plus one registry entry.

```python
@dataclass
class JudgeResult:
    judge_id: str
    dim_scores: dict[str, float]    # per-dimension 0–5
    weighted_total: float
    verdict: str                    # band label
    findings: list[Finding]
    measured_at: str
    notes: str
```

`Finding` carries `{tier, issue, fix}`. Tiers are `critical` / `important` / `suggestion`. The orchestrator promotes anything `critical` or `important` into the AUDIT.md severity-banded callouts; suggestions are kept but not gated on.

---

## Run

The judges operate on a `proposal-ops` data layout that this repo does **not** ship — it ships the evaluation code plus a sanitized example output. To actually run end-to-end you need:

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

If you only want the deterministic surface, the LLM judges and auditors are isolated under `services/judges/auditors/` and can be skipped — the deterministic layer alone produces a usable composite for batch triage.

---

## Where it fits

The pattern generalizes to any high-stakes LLM application where a single grader is too risky to trust:

- **LLM evaluation harnesses** for any generated artifact (code, docs, marketing, regulated outputs)
- **Scalable-oversight** experiments where a constrained verifier sits behind a more powerful generator
- **Automated red-teaming** — repurpose the paired-auditor slot to score adversarial attempts
- **Constitutional / rubric-graded** content workflows in regulated domains

---

## License

MIT.
