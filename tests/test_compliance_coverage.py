"""tests/test_compliance_coverage.py — Phase 3 verification for compliance_coverage judge.

Run:
    .venv/bin/pytest tests/test_compliance_coverage.py -v
"""
from __future__ import annotations
import json
import sys
import unittest.mock as mock
from pathlib import Path
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from services.judges.compliance_coverage import (
    _requirement_section_coverage,
    _eval_criteria_addressed,
    _no_hard_disqualifiers_triggered,
    score,
    WEIGHTS,
    WEIGHTS_LEGACY,
)


# ---------------------------------------------------------------------------
# Unit: empty matrix → legacy fallback
# ---------------------------------------------------------------------------

def test_empty_matrix_fallback():
    """Empty matrix triggers legacy scoring with an info finding to run intake."""
    empty_matrix = {"requirements": [], "evaluation_summary": {"total_points": None,
                                                                "criteria": [],
                                                                "hard_disqualifiers": []}}
    with mock.patch("services.judges.compliance_coverage.load_compliance_matrix", return_value=empty_matrix):
        result = score("hartford_vt_org_2026")

    assert result.verdict != "error", f"Should not error on empty matrix, got: {result.verdict}"
    assert "mode=legacy" in (result.notes or ""), f"Expected legacy mode in notes: {result.notes}"
    intake_findings = [f for f in result.findings
                       if "rfp_intake" in f.get("fix", "") or "rfp_intake" in f.get("issue", "")]
    assert len(intake_findings) >= 1, "Expected at least one finding recommending rfp_intake"
    # Legacy weights sum to 1.0
    assert abs(sum(WEIGHTS_LEGACY.values()) - 1.0) < 0.001


def test_full_weights_sum():
    """Full-mode weights must sum to 1.0."""
    assert abs(sum(WEIGHTS.values()) - 1.0) < 0.001


# ---------------------------------------------------------------------------
# Unit: requirement_section_coverage scoring
# ---------------------------------------------------------------------------

def test_scope_coverage_partial():
    """3 of 4 scope requirements addressed → score ~3.75."""
    matrix = {
        "requirements": [
            {"category": "scope", "proposal_section": "scope_and_methodology",
             "must_cover": ["milestone", "deliverable"]},
            {"category": "scope", "proposal_section": "scope_and_methodology",
             "must_cover": ["timeline", "phases"]},
            {"category": "scope", "proposal_section": "project_team",
             "must_cover": ["lead consultant", "percent effort"]},
            {"category": "scope", "proposal_section": "past_performance",
             "must_cover": ["references", "comparable"]},
        ]
    }
    # DOCX text covers 3 of 4 sections with keywords
    docx_text = (
        "scope and methodology\nmilestone deliverable timeline phases work plan\n"
        "project team\nlead consultant percent effort staffing\n"
        "firm overview\nno past performance section here"
    )
    cov_score, notes = _requirement_section_coverage(docx_text, matrix)
    assert cov_score == pytest.approx(3.75, abs=0.1), \
        f"Expected ~3.75 for 3/4 coverage, got: {cov_score}"


def test_scope_coverage_full():
    """All scope requirements addressed → score 5.0."""
    matrix = {
        "requirements": [
            {"category": "scope", "proposal_section": "scope_and_methodology",
             "must_cover": ["methodology"]},
        ]
    }
    docx_text = "scope and methodology\nOur methodology is detailed here."
    cov_score, _ = _requirement_section_coverage(docx_text, matrix)
    assert cov_score == pytest.approx(5.0, abs=0.1)


def test_scope_coverage_no_scope_reqs():
    """No scope requirements → neutral fallback score 3.0."""
    matrix = {"requirements": [{"category": "eval_criteria", "points": 35}]}
    cov_score, notes = _requirement_section_coverage("some docx text", matrix)
    assert cov_score == 3.0
    assert "run rfp_intake" in notes[0]


# ---------------------------------------------------------------------------
# Unit: hard disqualifier detection
# ---------------------------------------------------------------------------

def test_hard_disqualifier_cost_in_tech_volume():
    """Dollar amounts in tech DOCX trigger a hard-disqualifier violation."""
    matrix = {
        "requirements": [
            {"hard_disqualifier": True,
             "text": "No cost information shall appear in the technical volume."}
        ],
        "evaluation_summary": {
            "hard_disqualifiers": ["No cost information shall appear in the technical volume."]
        }
    }
    docx_text = "The proposed fee is $150,000 for the engagement."
    hd_score, violations = _no_hard_disqualifiers_triggered(docx_text, matrix)
    assert hd_score < 5.0, f"Expected score < 5.0 when cost in tech volume, got: {hd_score}"
    assert len(violations) >= 1, "Expected at least one violation"


def test_hard_disqualifier_no_violation():
    """No dollar amounts in tech volume → score 5.0."""
    matrix = {
        "requirements": [
            {"hard_disqualifier": True,
             "text": "No cost information shall appear in the technical volume."}
        ],
        "evaluation_summary": {"hard_disqualifiers": [
            "No cost information shall appear in the technical volume."
        ]}
    }
    docx_text = "Our team has extensive experience in organizational assessment."
    hd_score, violations = _no_hard_disqualifiers_triggered(docx_text, matrix)
    assert hd_score == 5.0
    assert len(violations) == 0


def test_hard_disqualifier_empty_rules():
    """No hard disqualifiers in matrix → score 5.0."""
    matrix = {"requirements": [], "evaluation_summary": {"hard_disqualifiers": []}}
    hd_score, violations = _no_hard_disqualifiers_triggered("some text", matrix)
    assert hd_score == 5.0
    assert len(violations) == 0


# ---------------------------------------------------------------------------
# Unit: eval_criteria_addressed
# ---------------------------------------------------------------------------

def test_eval_criteria_addressed_with_sections():
    """Eval criteria with sections present in DOCX → high score."""
    matrix = {
        "requirements": [
            {"category": "eval_criteria", "points": 35, "proposal_section": "scope_and_methodology"},
            {"category": "eval_criteria", "points": 35, "proposal_section": "firm_qualifications"},
        ]
    }
    docx_text = "scope and methodology\nDetailed approach here.\nfirm qualifications\nOur background."
    eval_score, notes = _eval_criteria_addressed(docx_text, matrix)
    assert eval_score == pytest.approx(5.0, abs=0.5), f"Expected high score, got: {eval_score}"


def test_eval_criteria_no_points_rows():
    """No eval_criteria with points → fallback 3.0."""
    matrix = {"requirements": [{"category": "scope", "points": None}]}
    eval_score, notes = _eval_criteria_addressed("some text", matrix)
    assert eval_score == 3.0
    assert "run rfp_intake" in notes[0]


# ---------------------------------------------------------------------------
# Integration: full judge on Hartford (uses real rfp_structure, no API)
# ---------------------------------------------------------------------------

def test_compliance_coverage_hartford_full_mode():
    """Hartford with a synthetic non-empty matrix scores with full-mode dimensions."""
    synthetic_matrix = {
        "rfp_id": "hartford_vt_org_2026",
        "extraction_method": "merged",
        "requirements": [
            {"category": "eval_criteria", "points": 35, "text": "Qualifications",
             "mandatory": True, "hard_disqualifier": False,
             "proposal_section": "firm_qualifications", "must_cover": ["experience", "municipal"],
             "criterion": "Qualifications"},
            {"category": "eval_criteria", "points": 35, "text": "Methodology",
             "mandatory": True, "hard_disqualifier": False,
             "proposal_section": "scope_and_methodology", "must_cover": ["methodology", "phases"],
             "criterion": "Methodology"},
            {"category": "scope", "points": None, "text": "Three professional references",
             "mandatory": True, "hard_disqualifier": False,
             "proposal_section": "past_performance", "must_cover": ["references", "comparable"]},
            {"category": "mandatory_submittal", "points": None, "text": "Conflict of Interest",
             "mandatory": True, "hard_disqualifier": True,
             "proposal_section": "attachments", "must_cover": []},
        ],
        "evaluation_summary": {"total_points": 100, "criteria": [], "hard_disqualifiers": []},
    }
    with mock.patch("services.judges.compliance_coverage.load_compliance_matrix",
                    return_value=synthetic_matrix):
        result = score("hartford_vt_org_2026")

    assert "mode=full" in (result.notes or ""), f"Expected full mode, got: {result.notes}"
    assert result.verdict != "error"
    assert result.weighted_total > 0, f"Expected weighted_total > 0, got: {result.weighted_total}"
    # Phase 3 weights present
    assert "requirement_section_coverage" in result.dim_scores
    assert "eval_criteria_addressed" in result.dim_scores
    assert "no_hard_disqualifiers_triggered" in result.dim_scores
