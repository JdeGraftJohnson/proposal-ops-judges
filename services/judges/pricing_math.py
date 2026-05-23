"""pricing_math — deterministic half of pricing-proposal-judge.

Measures: GSA-benchmark formula recompute (per labor category, if rate table present);
validity-window present; fill-in-place price-page artifact referenced if RFP requires one.
"""
from __future__ import annotations
import re
from pathlib import Path

from .base import (
    JudgeResult, band, compute_weighted_total,
    pricing_docx_path, extract_docx_text, load_rfp, load_yaml, DATA,
)

WEIGHTS = {
    "validity_window_present": 0.20,
    "gsa_math_consistency": 0.30,
    "price_page_artifact_referenced": 0.20,
    "rate_table_completeness": 0.20,
    "transparent_derivation": 0.10,
}


def score(rfp_id: str) -> JudgeResult:
    rfp = load_rfp(rfp_id)
    findings = []
    text = extract_docx_text(pricing_docx_path(rfp_id))

    if not text:
        return JudgeResult(
            judge_id="pricing_math",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="error",
            findings=[{"tier": "critical", "issue": "Pricing DOCX missing", "fix": "Run render_proposal.py."}],
        )

    # 1. Validity window — look for "valid for N days" / "180 days" etc.
    validity_score = 5 if re.search(r"\bvalid(ity)?\b.{0,40}\b\d{2,4}\s*days?\b", text, re.I) else 0
    if validity_score == 0:
        findings.append({"tier": "important", "issue": "No validity-window statement detected",
                         "fix": "Add 'Pricing valid for 180 days from submission.' to the Pricing DOCX."})

    # 2. GSA-benchmark math consistency — if pattern is gsa_benchmark, recompute
    pricing_id = (rfp.get("pricing_pattern") or "")
    if not pricing_id:
        # Resolve from category manifest if RFP didn't specify directly
        cat = rfp.get("category")
        if cat:
            manifest = load_yaml(DATA / "rfp_categories" / f"{cat}.yml")
            pricing_id = manifest.get("pricing_template", "")

    gsa_score = 5  # default pass if pattern isn't gsa_benchmark
    if pricing_id == "gsa_benchmark":
        # Try to find numeric rate triples in the rendered text: "$gsa_low" "$gsa_high" "$cyfi_base"
        rate_lines = re.findall(
            r"GSA\s*\$(\d+(?:\.\d+)?)\s*[–-]\s*\$(\d+(?:\.\d+)?).*?Cyfi base\s*\$(\d+(?:\.\d+)?)",
            text, re.I,
        )
        if not rate_lines:
            gsa_score = 0
            findings.append({"tier": "critical", "issue": "GSA-benchmark pattern selected but no rate-table rows found in pricing DOCX",
                             "fix": "Populate context['rate_table'] in render_proposal.py with per-labor-category rows."})
        else:
            mismatches = 0
            for lo, hi, base in rate_lines:
                lo, hi, base = float(lo), float(hi), float(base)
                expected = (lo + (lo + hi) / 2) / 2
                if abs(base - expected) / expected > 0.05:
                    mismatches += 1
            gsa_score = 5 if mismatches == 0 else max(0, 5 - mismatches)
            if mismatches:
                findings.append({"tier": "critical", "issue": f"{mismatches} rate row(s) deviate >5% from GSA-benchmark formula",
                                 "fix": "Recompute cyfi_base = (gsa_low + (gsa_low+gsa_high)/2) / 2 per row."})

    # 3. Price page artifact referenced — for Tucson-pattern RFPs (with pricing_artifact in structure)
    pp_artifact = rfp.get("pricing_artifact")
    if pp_artifact:
        ref_score = 5 if pp_artifact in text else 0
        if ref_score == 0:
            findings.append({"tier": "critical",
                             "issue": f"Pricing DOCX does not reference the authoritative price page '{pp_artifact}'",
                             "fix": f"Add a paragraph: 'See attached completed {pp_artifact} for the binding price page.'"})
    else:
        ref_score = 5  # n/a

    # 4. Rate table completeness — count "Cyfi base" occurrences as a proxy
    base_rows = len(re.findall(r"Cyfi base", text, re.I))
    rate_completeness = 5 if base_rows >= 3 else (3 if base_rows >= 1 else 0)

    # 5. Transparent derivation — look for "industry mean" or "GSA Low/High" language
    transparent_score = 5 if re.search(r"industry mean|GSA\s+(low|high|schedule)", text, re.I) else 2

    dim_scores = {
        "validity_window_present": validity_score,
        "gsa_math_consistency": gsa_score,
        "price_page_artifact_referenced": ref_score,
        "rate_table_completeness": rate_completeness,
        "transparent_derivation": transparent_score,
    }
    weighted = compute_weighted_total(dim_scores, WEIGHTS)
    return JudgeResult(
        judge_id="pricing_math",
        dim_scores=dim_scores,
        weighted_total=weighted,
        verdict=band(weighted),
        findings=findings,
        notes=f"pricing_pattern={pricing_id}",
    )
