"""tests/test_judges.py — Phase 2 verification for the 4 judge bug fixes.

Run:
    .venv/bin/pytest tests/test_judges.py -v
"""
from __future__ import annotations
import sys
from pathlib import Path
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


# ---------------------------------------------------------------------------
# Bug 1 — section_length routing (subcategory / override chain)
# ---------------------------------------------------------------------------

def test_section_length_mmcap_routing():
    """MMCAP has section_pattern_override=healthcare_consultant; must not load marine_city."""
    from services.judges.section_length import score
    result = score("mmcap_200018332")
    notes = result.notes or ""
    assert "healthcare_consultant" in notes, \
        f"Expected healthcare_consultant in notes, got: {notes}"
    assert "marine_city" not in notes, \
        f"marine_city pattern must not be loaded for MMCAP, got: {notes}"


def test_section_length_override_takes_priority():
    """section_pattern_override beats subcategory beats category."""
    from services.judges.section_length import score
    # Hartford has no override or subcategory — falls back to category=it_consulting
    result = score("hartford_vt_org_2026")
    notes = result.notes or ""
    assert "it_consulting" in notes, \
        f"Hartford should use it_consulting pattern, got: {notes}"


def test_section_length_invalid_rfp():
    """Non-existent rfp_id returns error verdict, not crash."""
    from services.judges.section_length import score
    result = score("nonexistent_rfp_99999")
    assert result.verdict == "error"


# ---------------------------------------------------------------------------
# Bug 2 — named_personnel no false positives
# ---------------------------------------------------------------------------

def test_named_personnel_not_implemented_without_proposed():
    """RFP without proposed_personnel returns not_implemented, not false-positive findings."""
    import yaml
    import tempfile
    import os
    # Create a minimal rfp_structure YAML with no proposed_personnel
    tmp_rfp_id = "test_no_proposed_personnel_99"
    rfp_path = REPO / "data" / "rfp_structures" / f"{tmp_rfp_id}.yml"
    try:
        rfp_path.write_text(yaml.dump({
            "id": tmp_rfp_id,
            "category": "it_consulting",
            "title": "Test RFP",
        }))
        from services.judges.named_personnel import score
        result = score(tmp_rfp_id)
        assert result.verdict == "not_implemented", \
            f"Expected not_implemented when proposed_personnel not set, got: {result.verdict}"
        important_findings = [f for f in result.findings if f.get("tier") == "important"]
        assert len(important_findings) == 0, \
            f"No important findings expected without proposed_personnel, got: {important_findings}"
    finally:
        rfp_path.unlink(missing_ok=True)


def test_named_personnel_scoped_to_proposed():
    """Judge checks only proposed_personnel=[cstaff_001, cstaff_002], not all 7 cstaff."""
    from services.judges import named_personnel
    from services.judges.base import load_rfp
    rfp = load_rfp("hartford_vt_org_2026")
    proposed = rfp.get("proposed_personnel", [])
    assert len(proposed) == 2, f"Hartford should have 2 proposed_personnel, got: {proposed}"
    assert "cstaff_001" in proposed
    assert "cstaff_002" in proposed

    result = named_personnel.score("hartford_vt_org_2026")
    notes = result.notes or ""
    # proposed=2 in notes — not proposed=7
    assert "proposed=2" in notes, \
        f"Expected proposed=2 in notes, got: {notes}"


# ---------------------------------------------------------------------------
# Bug 3 — pricing_math error in composite
# ---------------------------------------------------------------------------

def test_pricing_math_error_in_composite():
    """pricing_math error must contribute 0.0 to composite, not be excluded."""
    from services.judges.run_all import _composite_score

    # Simulate a pricing_math error result
    pricing_error = {
        "judge_id": "pricing_math",
        "weighted_total": 0.0,
        "verdict": "error",
    }
    score = _composite_score(pricing_error)
    assert score == 0.0, \
        f"pricing_math error must return 0.0 for composite, got: {score}"


def test_other_error_excluded_from_composite():
    """Non-pricing errors are still excluded from composite (not_implemented / error)."""
    from services.judges.run_all import _composite_score

    other_error = {
        "judge_id": "styling",
        "weighted_total": 0.0,
        "verdict": "error",
    }
    score = _composite_score(other_error)
    assert score is None, \
        f"Non-pricing errors must return None (excluded), got: {score}"

    not_implemented = {
        "judge_id": "past_perf_coverage",
        "weighted_total": 0.0,
        "verdict": "not_implemented",
    }
    score = _composite_score(not_implemented)
    assert score is None, \
        f"not_implemented must return None (excluded), got: {score}"


def test_composite_zero_when_pricing_missing():
    """Full run composite must drop to 0.0 when pricing DOCX is missing (no pricing doc = hard gate)."""
    from services.judges.run_all import run
    # Both test RFPs have no pricing DOCX — composite must be 0.0
    sc = run("hartford_vt_org_2026", judges_filter=["pricing_math"])
    assert sc["composite_weighted_total"] == 0.0, \
        f"Expected composite 0.0 when pricing DOCX missing, got: {sc['composite_weighted_total']}"


# ---------------------------------------------------------------------------
# Bug 4 — onedrive_topology_drift not in JUDGES
# ---------------------------------------------------------------------------

def test_onedrive_not_in_judges():
    """onedrive_topology_drift must not be in the per-proposal JUDGES list."""
    from services.judges.run_all import JUDGES
    judge_names = [name for name, _ in JUDGES]
    assert "onedrive_topology_drift" not in judge_names, \
        f"onedrive_topology_drift must be removed from JUDGES, found in: {judge_names}"


def test_onedrive_in_repo_health_judges():
    """onedrive_topology_drift must be in REPO_HEALTH_JUDGES (repo hygiene, not proposal gate)."""
    from services.judges.run_all import REPO_HEALTH_JUDGES
    repo_health_names = [name for name, _ in REPO_HEALTH_JUDGES]
    assert "onedrive_topology_drift" in repo_health_names, \
        f"onedrive_topology_drift must be in REPO_HEALTH_JUDGES, got: {repo_health_names}"
