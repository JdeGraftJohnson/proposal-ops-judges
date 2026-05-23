"""compliance_coverage — deterministic half of compliance-reviewer.

Phase 3 enhancement: replaces static 10-keyword heuristic with RFP-driven
evaluation against the enriched compliance_matrix.json from rfp_intake.py.

Dimensions:
  mandatory_form_attachment_presence  (0.30) — mandatory forms in attachments/
  requirement_section_coverage        (0.40) — scope reqs addressed in DOCX sections
  eval_criteria_addressed             (0.20) — scored eval criteria have section coverage
  no_hard_disqualifiers_triggered     (0.10) — no hard-disqualifier condition in DOCX text

Fallback: if matrix has 0 rows, falls back to legacy matrix_size + keyword scoring
with an info finding recommending `rfp_intake.py`.
"""
from __future__ import annotations
import re

from .base import (
    JudgeResult, band, compute_weighted_total,
    attachments_dir, extract_docx_text, technical_docx_path,
    load_compliance_matrix, load_rfp,
    _H2_MARKER, _H3_MARKER,
)

WEIGHTS = {
    "mandatory_form_attachment_presence": 0.30,
    "requirement_section_coverage": 0.40,
    "eval_criteria_addressed": 0.20,
    "no_hard_disqualifiers_triggered": 0.10,
}

# Legacy weights used when compliance matrix is empty (no intake run yet)
WEIGHTS_LEGACY = {
    "mandatory_form_attachment_presence": 0.40,
    "compliance_matrix_size": 0.20,
    "high_tier_keyword_coverage": 0.30,
    "no_unverified_claims": 0.10,
}

def _extract_section(docx_text: str, section_id: str) -> str:
    """Return the body of a named section using heading markers injected by extract_docx_text().

    Search order (mirrors section_length._find_section):
      1. H2 marker + key phrase (most authoritative)
      2. H3 marker + key phrase
      3. Plain text match bounded by next H2 marker
    Falls back through first-2-words and first-word if the full phrase is not found.
    """
    if not docx_text or not section_id:
        return ""
    text_lower = docx_text.lower()
    key = section_id.replace("_", " ").lower()

    parts = key.split()
    candidates = [key]
    if len(parts) > 1:
        candidates.append(" ".join(parts[:2]))
        candidates.append(parts[0])

    for cand in candidates:
        # H2-level match (authoritative section boundary)
        h2_target = _H2_MARKER.lower() + cand
        idx = text_lower.find(h2_target)
        if idx != -1:
            tail = docx_text[idx:]
            next_h2 = tail.find(_H2_MARKER, len(_H2_MARKER) + 1)
            return tail[:next_h2] if next_h2 != -1 else tail

        # H3-level match (sub-section boundary)
        h3_target = _H3_MARKER.lower() + cand
        idx = text_lower.find(h3_target)
        if idx != -1:
            tail = docx_text[idx:]
            next_h2 = tail.find(_H2_MARKER, len(_H3_MARKER) + 1)
            next_h3 = tail.find(_H3_MARKER, len(_H3_MARKER) + 1)
            ends = [e for e in (next_h2, next_h3) if e != -1]
            return tail[:min(ends)] if ends else tail

        # Plain text fallback bounded by next H2
        idx = text_lower.find(cand)
        if idx != -1:
            tail = docx_text[idx:]
            next_h2 = tail.find(_H2_MARKER, 1)
            return tail[:next_h2] if next_h2 != -1 else tail[:4000]

    return ""


def _requirement_section_coverage(docx_text: str, matrix: dict) -> tuple[float, list[str]]:
    """Score: fraction of scope requirements whose must_cover keywords appear in their section."""
    scope_reqs = [r for r in matrix.get("requirements", []) if r.get("category") == "scope"]
    if not scope_reqs:
        return 3.0, ["matrix has no scope requirements — run rfp_intake to enable full scoring"]

    hits = 0
    for req in scope_reqs:
        section_id = req.get("proposal_section") or ""
        must_cover = req.get("must_cover") or []
        if not must_cover:
            hits += 1  # no keywords to check — give credit
            continue
        section_text = _extract_section(docx_text, section_id) or docx_text
        if any(kw.lower() in section_text.lower() for kw in must_cover):
            hits += 1

    score = round(5.0 * hits / len(scope_reqs), 2)
    return score, [f"{hits}/{len(scope_reqs)} scope requirements addressed in proposal sections"]


def _eval_criteria_addressed(docx_text: str, matrix: dict) -> tuple[float, list[str]]:
    """Score: fraction of scored eval criteria that have section coverage in DOCX."""
    eval_reqs = [r for r in matrix.get("requirements", [])
                 if r.get("category") == "eval_criteria" and r.get("points")]
    if not eval_reqs:
        return 3.0, ["matrix has no eval_criteria with points — run rfp_intake to enable scoring"]

    hits = 0
    for req in eval_reqs:
        section_id = req.get("proposal_section") or ""
        if not section_id:
            hits += 1  # no section mapping — can't check, give credit
            continue
        section_text = _extract_section(docx_text, section_id)
        if section_text:
            hits += 1

    score = round(5.0 * hits / len(eval_reqs), 2)
    total_pts = sum(r.get("points", 0) or 0 for r in eval_reqs)
    return score, [f"{hits}/{len(eval_reqs)} eval criteria sections present ({total_pts} pts total)"]


def _no_hard_disqualifiers_triggered(docx_text: str, matrix: dict) -> tuple[float, list[str]]:
    """Score: detect if any hard-disqualifier condition appears in the technical DOCX.

    E.g. cost information in the technical volume is a hard disqualifier for some RFPs.
    Checks the evaluation_summary.hard_disqualifiers list from the matrix.
    """
    hard_rules = [
        r.get("text", "") for r in matrix.get("requirements", [])
        if r.get("hard_disqualifier")
    ]
    # Also check evaluation_summary.hard_disqualifiers
    hard_rules += matrix.get("evaluation_summary", {}).get("hard_disqualifiers", [])

    if not hard_rules:
        return 5.0, []

    # Specific checks derived from common hard rules
    violations = []
    text_lower = docx_text.lower()

    for rule in hard_rules:
        rule_lower = rule.lower()
        # Cost-in-tech-volume: price/dollar mentions in non-pricing sections
        if "cost" in rule_lower and "technical" in rule_lower:
            # Heuristic: pricing dollar amounts in the technical DOCX signal a separation
            # violation. Exclude: single-digit numbering artifacts ($1-$9), insurance/
            # liability/penalty/wage amounts (typically $1M, $2M, per-occurrence penalties,
            # living-wage rates). Flag only amounts that look like bid pricing (e.g., hourly
            # rates in four digits, contract totals in six+).
            _exclude_contexts = re.compile(
                r"(liability|insurance|penalty|wage|compensation|aggregate|occurrence|"
                r"tail|employers|general|professional|workers|living\s+wage)",
                re.I
            )
            raw_hits = [(m.group(), m.start()) for m in re.finditer(r"\$[\d,]+", docx_text)]
            dollar_hits = []
            for amt, pos in raw_hits:
                if re.match(r"^\$[1-9]$", amt):
                    continue  # single-digit numbering artifact
                ctx = docx_text[max(0, pos-80):pos+80]
                if _exclude_contexts.search(ctx):
                    continue  # insurance/penalty/wage context
                dollar_hits.append(amt)
            if dollar_hits:
                violations.append(f"Cost figures found in technical volume ({len(dollar_hits)} instances): {dollar_hits[:3]}")
        # Page limit: can't easily check from judge (no page count from docx text)
        # Portal-only submission: flag if checked

    score = 5.0 if not violations else max(0.0, 5.0 - len(violations))
    findings = [{"violation": v} for v in violations]
    return score, [v for v in violations]


def _legacy_score(rfp_id: str, rfp: dict, matrix: dict, text: str) -> tuple[dict, list]:
    """Fallback scoring when intake hasn't been run (empty matrix)."""
    findings = []

    mandatory_forms = rfp.get("mandatory_forms", []) or []
    att_dir = attachments_dir(rfp_id)
    if att_dir.exists():
        names = {re.sub(r"__(FILL_IN_PLACE|VERBATIM|MISSING_TEMPLATE|REQUIRED_FORM)$", "", p.stem)
                 for p in att_dir.iterdir() if p.is_file()}
    else:
        names = set()
    present = sum(1 for f in mandatory_forms if f in names)
    for form in mandatory_forms:
        if form not in names:
            findings.append({"tier": "critical",
                             "issue": f"Mandatory form '{form}' missing from out/{rfp_id}/attachments/",
                             "fix": f"Add '{form}' to the category manifest or seed templates/attachments/{form}.docx."})
    attach_score = round(present / len(mandatory_forms) * 5) if mandatory_forms else 5

    req_count = len(matrix.get("requirements", []))
    matrix_score = 5 if req_count >= 30 else (3 if req_count >= 10 else 0)
    findings.append({
        "tier": "info",
        "issue": f"compliance_matrix.json has {req_count} requirements — full RFP-driven scoring disabled",
        "fix": f"Run: .venv/bin/python services/rfp_intake.py --rfp {rfp_id} --pdf <path>",
    })

    high_tier_terms = ["compliance", "insurance", "WMBE", "key personnel", "past performance",
                       "schedule", "deliverable", "quality", "subcontractor", "signatory"]
    hits = sum(1 for t in high_tier_terms if re.search(t, text, re.I))
    kw_score = round(hits / len(high_tier_terms) * 5)

    fluff_terms = ["world[- ]class", "best[- ]in[- ]class", "leading provider",
                   "industry[- ]leading", "synerg(y|ize)", "leverage"]
    fluff_hits = sum(len(re.findall(p, text, re.I)) for p in fluff_terms)
    fluff_score = 5 if fluff_hits == 0 else max(0, 5 - fluff_hits)
    if fluff_hits:
        findings.append({"tier": "suggestion",
                         "issue": f"Draft contains {fluff_hits} marketing-fluff phrase(s)",
                         "fix": "Replace fluff with concrete claims."})

    dim_scores = {
        "mandatory_form_attachment_presence": attach_score,
        "compliance_matrix_size": matrix_score,
        "high_tier_keyword_coverage": kw_score,
        "no_unverified_claims": fluff_score,
    }
    return dim_scores, findings


def score(rfp_id: str) -> JudgeResult:
    rfp = load_rfp(rfp_id)
    if not rfp:
        return JudgeResult(
            judge_id="compliance_coverage",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="error",
            findings=[{"tier": "critical",
                       "issue": f"data/rfp_structures/{rfp_id}.yml not found",
                       "fix": "Add RFP structure file."}],
        )

    matrix = load_compliance_matrix(rfp_id)
    req_count = len(matrix.get("requirements", []))

    # Use legacy scoring if intake hasn't been run yet
    if req_count == 0:
        text = extract_docx_text(technical_docx_path(rfp_id))
        dim_scores, findings = _legacy_score(rfp_id, rfp, matrix, text)
        weighted = compute_weighted_total(dim_scores, WEIGHTS_LEGACY)
        return JudgeResult(
            judge_id="compliance_coverage",
            dim_scores=dim_scores,
            weighted_total=weighted,
            verdict=band(weighted),
            findings=findings,
            notes=f"mode=legacy matrix_rows=0 — run rfp_intake for full scoring",
        )

    # Full RFP-driven scoring (Phase 3)
    mandatory_forms = rfp.get("mandatory_forms", []) or []
    att_dir = attachments_dir(rfp_id)
    findings = []

    # Dimension 1: mandatory form attachment presence (0.30)
    if att_dir.exists():
        names = {re.sub(r"__(FILL_IN_PLACE|VERBATIM|MISSING_TEMPLATE|REQUIRED_FORM)$", "", p.stem)
                 for p in att_dir.iterdir() if p.is_file()}
    else:
        names = set()
    present = sum(1 for f in mandatory_forms if f in names)
    for form in mandatory_forms:
        if form not in names:
            findings.append({
                "tier": "critical",
                "issue": f"Mandatory form '{form}' missing from out/{rfp_id}/attachments/",
                "fix": f"Add '{form}' to the category manifest or seed templates/attachments/{form}.docx.",
            })
    attach_score = round(present / len(mandatory_forms) * 5) if mandatory_forms else 5

    text = extract_docx_text(technical_docx_path(rfp_id))

    # Build RFP-specific keyword list from matrix (replaces hardcoded 10-word list)
    rfp_keywords = list({
        kw.lower()
        for req in matrix.get("requirements", [])
        for kw in (req.get("must_cover") or [])
    })

    # Dimension 2: requirement_section_coverage (0.40)
    cov_score, cov_notes = _requirement_section_coverage(text, matrix)
    for note in cov_notes:
        if "0/" in note:
            findings.append({"tier": "important", "issue": note,
                             "fix": "Review scope requirements in compliance_matrix.json and ensure each proposal section addresses its must_cover keywords."})

    # Dimension 3: eval_criteria_addressed (0.20)
    eval_score, eval_notes = _eval_criteria_addressed(text, matrix)
    for note in eval_notes:
        if "/" in note and not note.startswith("matrix"):
            parts = note.split("/")
            if parts and parts[0].strip().isdigit() and int(parts[0].strip()) < int(parts[1].split()[0]):
                findings.append({"tier": "important", "issue": note,
                                 "fix": "Ensure each scored evaluation criterion has a dedicated proposal section."})

    # Dimension 4: no_hard_disqualifiers_triggered (0.10)
    hd_score, hd_violations = _no_hard_disqualifiers_triggered(text, matrix)
    for v in hd_violations:
        findings.append({"tier": "critical", "issue": v,
                         "fix": "Remove cost figures from technical volume; cost belongs in the pricing proposal only."})

    dim_scores = {
        "mandatory_form_attachment_presence": attach_score,
        "requirement_section_coverage": cov_score,
        "eval_criteria_addressed": eval_score,
        "no_hard_disqualifiers_triggered": hd_score,
    }
    weighted = compute_weighted_total(dim_scores, WEIGHTS)
    return JudgeResult(
        judge_id="compliance_coverage",
        dim_scores=dim_scores,
        weighted_total=weighted,
        verdict=band(weighted),
        findings=findings,
        notes=(f"mode=full matrix_rows={req_count} "
               f"mandatory_forms={len(mandatory_forms)} attach_found={present} "
               f"rfp_keywords={len(rfp_keywords)}"),
    )
