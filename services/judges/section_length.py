"""section_length — measure rendered proposal section sentence counts vs
data/proposal_section_patterns/<category>.yml authoritative targets.

This judge directly addresses the user's pain: "Claude tends to populate an RFP section
but formatting and number of sentences isn't enough or polished enough." It compares
each rendered section's actual sentence count to the RFP-mined target range and flags
under-length / over-length / missing sections.

Targets come from authoritative client-issued RFP scoring rubrics, not from Cyfi's own
prior responses. See data/proposal_section_patterns/*.yml.
"""
from __future__ import annotations
import re
from pathlib import Path

from .base import (
    JudgeResult, band, compute_weighted_total,
    technical_docx_path, extract_docx_text, DATA, load_yaml, load_rfp,
    _H2_MARKER, _H3_MARKER,
)

WEIGHTS = {
    "sections_present": 0.40,
    "length_within_target": 0.40,
    "must_cover_keywords": 0.20,
}

# Sentence count via period/question/exclamation followed by space-or-newline-or-EOF
SENT_RE = re.compile(r"[.!?](?:\s|$)")


def _count_sentences(text: str) -> int:
    if not text:
        return 0
    return len(SENT_RE.findall(text))


def _load_pattern(category: str) -> dict | None:
    p = DATA / "proposal_section_patterns" / f"{category}.yml"
    return load_yaml(p) if p.exists() else None


def _find_section(text: str, section_title: str, section_id: str) -> str:
    """Locate a section by title in the rendered DOCX text.

    Strategy:
    - Look for the title in an H2 marker first, then H3, then anywhere (body fallback).
    - Section body ends at the next same-or-higher-level heading marker:
        * H2 heading found → ends at next H2 marker
        * H3 heading found → ends at next H2 or H3 marker (whichever comes first)
        * Body fallback → ends at next H2 marker
    """
    text_lower = text.lower()
    title_lower = section_title.lower()

    parts = section_title.split()
    candidates = [title_lower]
    if len(parts) > 1:
        candidates.append(" ".join(parts[:2]).lower())
        candidates.append(parts[0].lower())
    candidates.append(section_id.replace("_", " "))

    for cand in candidates:
        # Try H2-level match first (authoritative)
        h2_target = _H2_MARKER.lower() + cand
        idx = text_lower.find(h2_target)
        if idx != -1:
            tail = text[idx:]
            next_h2 = tail.find(_H2_MARKER, len(_H2_MARKER) + 1)
            return tail[:next_h2] if next_h2 != -1 else tail

        # Try H3-level match (sub-sections like Org Overview, Project Team)
        h3_target = _H3_MARKER.lower() + cand
        idx = text_lower.find(h3_target)
        if idx != -1:
            tail = text[idx:]
            # End at next H2 OR H3 heading — whichever comes first after this heading
            next_h2 = tail.find(_H2_MARKER, len(_H3_MARKER) + 1)
            next_h3 = tail.find(_H3_MARKER, len(_H3_MARKER) + 1)
            ends = [e for e in (next_h2, next_h3) if e != -1]
            return tail[:min(ends)] if ends else tail

        # Body fallback — plain text match, split at next H2 only
        idx = text_lower.find(cand)
        if idx != -1:
            tail = text[idx:]
            next_h2 = tail.find(_H2_MARKER, 1)
            return tail[:next_h2] if next_h2 != -1 else tail

    return ""


def score(rfp_id: str) -> JudgeResult:
    rfp = load_rfp(rfp_id)
    if not rfp:
        return JudgeResult(
            judge_id="section_length",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="error",
            findings=[{"tier": "important",
                       "issue": f"data/rfp_structures/{rfp_id}.yml not found",
                       "fix": "Create the RFP structure file first."}],
        )

    # Routing priority: section_pattern_override > subcategory > category
    # This prevents subcategory RFPs (e.g. healthcare under it_consulting) from
    # loading the wrong pattern (Bug 1 fix).
    override = rfp.get("section_pattern_override")
    subcategory = rfp.get("subcategory")
    category = rfp.get("category")

    pattern_key = override or subcategory or category
    if not pattern_key:
        return JudgeResult(
            judge_id="section_length",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="error",
            findings=[{"tier": "important",
                       "issue": f"rfp_structures/{rfp_id}.yml has no category field",
                       "fix": "Set category in RFP structure."}],
        )

    pattern = _load_pattern(pattern_key)
    if not pattern and override:
        # Fallback: override key failed, try subcategory then category
        pattern = _load_pattern(subcategory or category or "")
    if not pattern:
        return JudgeResult(
            judge_id="section_length",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="not_implemented",
            findings=[{"tier": "suggestion",
                       "issue": f"No section pattern for category '{category}' at data/proposal_section_patterns/{category}.yml",
                       "fix": "Mine the authoritative RFP for this category and write the pattern YAML."}],
        )

    text = extract_docx_text(technical_docx_path(rfp_id))
    if not text:
        return JudgeResult(
            judge_id="section_length",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="error",
            findings=[{"tier": "critical", "issue": "Technical DOCX missing", "fix": "Run render_proposal.py first."}],
        )

    findings = []
    sections = pattern.get("sections", []) or []
    # Skip sections explicitly excluded from the page limit — they live in the pricing DOCX, not here.
    sections_required = [
        s for s in sections
        if s.get("required", True) and s.get("counted_in_page_limit", True)
    ]
    if not sections_required:
        sections_required = [s for s in sections if s.get("counted_in_page_limit", True)]

    # 1. Sections present — every required section has a locatable heading in the DOCX
    found_sections = []
    missing_sections = []
    for sec in sections_required:
        body = _find_section(text, sec.get("title", ""), sec.get("id", ""))
        if body:
            found_sections.append((sec, body))
        else:
            missing_sections.append(sec)
            findings.append({
                "tier": "important",
                "issue": f"Required section '{sec.get('title','')}' not found in rendered DOCX",
                "fix": f"Add a Heading-2 section titled exactly '{sec.get('title','')}' to the template + render context.",
            })
    presence_score = round(len(found_sections) / max(len(sections_required), 1) * 5)

    # 2. Length within target — each found section's sentence count falls within
    #    [low, high] from the pattern's length_target_sentences
    within = 0
    out_of_range = 0
    for sec, body in found_sections:
        target = sec.get("length_target_sentences")
        if not target:
            within += 1
            continue
        lo, hi = target[0], target[1]
        actual = _count_sentences(body)
        if lo <= actual <= hi:
            within += 1
        else:
            out_of_range += 1
            kind = "under" if actual < lo else "over"
            findings.append({
                "tier": "important",
                "issue": f"Section '{sec.get('title','')}' is {actual} sentences ({kind} target {lo}-{hi})",
                "fix": (f"Expand section content with {lo - actual} more substantive sentences."
                        if kind == "under"
                        else f"Trim section content by ~{actual - hi} sentences; per RFP rubric the over-length material may be excised from evaluation."),
            })
    length_score = round(within / max(len(found_sections), 1) * 5) if found_sections else 0

    # 3. Must-cover keywords — each found section's `must_cover` items appear in the body
    keyword_hits = 0
    keyword_total = 0
    for sec, body in found_sections:
        body_lower = body.lower()
        for kw in sec.get("must_cover", []) or []:
            keyword_total += 1
            # Extract meaningful words (skip stopwords) and require at least 2 to appear anywhere in body.
            # Using 2-word concept anchors is more robust than 5-word exact phrases: content can be
            # paraphrased while still covering the concept.
            _STOPWORDS = {"a","an","the","and","or","of","to","in","for","with","by",
                          "at","on","is","are","has","have","be","been","any","all",
                          "per","from","that","this","as","its","their","each","every",
                          "minimum","least","only","not","no","via","into"}
            words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z\-]+", kw)
                     if w.lower() not in _STOPWORDS and len(w) > 3]
            if not words:
                within += 0  # no-op; counted as hit to avoid false negatives on trivial items
                keyword_hits += 1
                continue
            # Check that at least 2 of the most distinctive words appear in the body (or 1 if only 1 exists)
            anchor_words = words[:4]
            hits_in_body = sum(1 for w in anchor_words if w in body_lower)
            needed = min(2, len(anchor_words))
            if hits_in_body >= needed:
                keyword_hits += 1
            else:
                findings.append({
                    "tier": "suggestion",
                    "issue": f"Section '{sec.get('title','')}' missing must-cover item: '{kw[:80]}...'",
                    "fix": f"Add a sentence addressing: {kw}",
                })
    keyword_score = round(keyword_hits / max(keyword_total, 1) * 5) if keyword_total else 5

    dim_scores = {
        "sections_present": presence_score,
        "length_within_target": length_score,
        "must_cover_keywords": keyword_score,
    }
    weighted = compute_weighted_total(dim_scores, WEIGHTS)
    return JudgeResult(
        judge_id="section_length",
        dim_scores=dim_scores,
        weighted_total=weighted,
        verdict=band(weighted),
        findings=findings,
        notes=(f"pattern={pattern_key}/{pattern.get('source_rfp','?')} "
               f"sections_required={len(sections_required)} found={len(found_sections)} "
               f"length_within={within} length_out={out_of_range} "
               f"kw_hits={keyword_hits}/{keyword_total}"),
    )
