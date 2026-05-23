"""past_perf_coverage — fabrication check + category-relevance proxy.

Deterministic half of past-perf-judge. Checks every PP citation in the rendered draft
is backed by a YAML entry in data/past_performance/. Flags fabrication risk.
"""
from __future__ import annotations
from pathlib import Path

from .base import (
    JudgeResult, band, compute_weighted_total,
    technical_docx_path, extract_docx_text, DATA, load_yaml,
)

WEIGHTS = {
    "no_fabrication": 0.60,
    "yaml_pp_used_in_draft": 0.30,
    "diversity_of_citations": 0.10,
}


def score(rfp_id: str) -> JudgeResult:
    text = extract_docx_text(technical_docx_path(rfp_id)).lower()
    findings = []

    pp_dir = DATA / "past_performance"
    if not pp_dir.exists():
        return JudgeResult(
            judge_id="past_perf_coverage",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="error",
            findings=[{"tier": "critical", "issue": "data/past_performance/ missing", "fix": "Seed PP YAMLs."}],
        )

    pp_entries = [load_yaml(p) for p in pp_dir.glob("*.yml")]
    pp_clients = {pp.get("client", "").lower(): pp for pp in pp_entries if pp.get("client")}

    # Build a corpus of all text across all YAML fields for broad matching
    # (client names, scope descriptions, outcomes, keywords — all are legitimate provenance)
    def _pp_corpus(pp: dict) -> str:
        parts = [
            pp.get("client", ""), pp.get("scope", ""),
            " ".join(pp.get("outcomes", []) or []),
            " ".join(pp.get("keywords", []) or []),
            pp.get("id", ""),
        ]
        return " ".join(str(p) for p in parts).lower()

    pp_full_corpus = " ".join(_pp_corpus(pp) for pp in pp_entries)

    # 1. No fabrication: any prominent client/agency name in draft must appear in YAML
    # Heuristic — look for client phrases known to be cited: "Social Security", "South Carolina", "CDC", "Maximo", "PwC"
    sentinel_phrases = [
        "social security administration", "south carolina department of public health",
        "centers for disease control", "cdc", "ibm maximo", "pwc",
    ]
    cited = [s for s in sentinel_phrases if s in text]
    matched_in_yaml = 0
    unmatched = []
    for citation in cited:
        # Check client field first, then fall back to full corpus (scope, outcomes, keywords, id)
        if any(citation in client_lc for client_lc in pp_clients) or citation in pp_full_corpus:
            matched_in_yaml += 1
        else:
            unmatched.append(citation)
    if cited:
        no_fab_score = round(matched_in_yaml / len(cited) * 5)
    else:
        no_fab_score = 5  # no citations is suspicious but not fabrication
    if unmatched:
        for u in unmatched:
            findings.append({
                "tier": "critical",
                "issue": f"Draft cites '{u}' but no YAML entry in data/past_performance/ matches",
                "fix": f"Add a YAML file in data/past_performance/ for the citation, or remove the citation.",
            })

    # 2. YAML PP used in draft — for each YAML, was it cited?
    used = 0
    for pp in pp_entries:
        cl = pp.get("client", "").lower()
        if cl and cl[:30] in text:
            used += 1
    if pp_entries:
        usage_score = round(used / len(pp_entries) * 5)
    else:
        usage_score = 0
    if used == 0 and pp_entries:
        findings.append({
            "tier": "important",
            "issue": "No YAML past-performance entries cited in draft",
            "fix": "Pull past_perf_preferred from the category manifest into the template loop.",
        })

    # 3. Diversity of citations — at least 3 distinct
    diversity_score = 5 if used >= 3 else (3 if used >= 2 else 0)

    dim_scores = {
        "no_fabrication": no_fab_score,
        "yaml_pp_used_in_draft": usage_score,
        "diversity_of_citations": diversity_score,
    }
    weighted = compute_weighted_total(dim_scores, WEIGHTS)
    return JudgeResult(
        judge_id="past_perf_coverage",
        dim_scores=dim_scores,
        weighted_total=weighted,
        verdict=band(weighted),
        findings=findings,
        notes=f"yaml_count={len(pp_entries)} cited_in_draft={used}",
    )
