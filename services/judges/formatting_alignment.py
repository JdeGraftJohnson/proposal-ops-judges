"""formatting_alignment — deterministic typography micro-decisions.

Measures: alignment distribution consistency, line spacing per style, paragraph spacing,
font face declared per spec, font-size hierarchy proportionality, font weight on headings,
font color on headings, list-style usage (Word List Bullet vs hand-typed •), page-break placement.

Brand spec (from Cyfi_Security_Branding.md):
- H1 Aptos Display Bold 20pt #2ECC71
- H2 Aptos Display Bold 16pt #2ECC71
- H3 Roboto Bold 13pt #2ECC71
- Body Roboto Regular 10–11pt
"""
from __future__ import annotations
from collections import Counter
from pathlib import Path

from .base import JudgeResult, band, compute_weighted_total, technical_docx_path

WEIGHTS = {
    "paragraph_alignment_consistency": 0.10,
    "line_spacing_consistency": 0.05,
    "paragraph_spacing": 0.05,
    "font_face_declared": 0.10,
    "font_size_hierarchy": 0.10,
    "font_weight_bold_usage": 0.10,
    "font_color": 0.10,
    "run_level_overrides": 0.20,   # catches inline font/size/color overrides invisible to style checks
    "list_formatting": 0.05,
    "hyphenation_widows_orphans": 0.05,
    "page_break_placement": 0.05,
    "table_alignment": 0.05,
}

BRAND = {
    "Heading 1": {"font": "Aptos Display", "pt": 20, "bold": True,  "color": "FFFFFF"},
    "Heading 2": {"font": "Aptos Display", "pt": 16, "bold": True,  "color": "FFFFFF"},
    "Heading 3": {"font": "Roboto",        "pt": 13, "bold": True,  "color": "FFFFFF"},
    "Normal":    {"font": "Roboto",        "pt": 11, "bold": False, "color": "FFFFFF"},
}


def _pt(size):
    """python-docx returns sizes in EMU when read from XML or as Pt object. Normalise to int pt."""
    if size is None:
        return None
    if hasattr(size, "pt"):
        return int(size.pt)
    return int(size)


def _check_run_overrides(d, findings: list) -> int:
    """Scan every run for font face / size / color overrides that contradict the paragraph style.

    Returns a 0–5 score. Findings are appended in-place (capped at 8 to keep the report readable;
    violation *count* continues past the cap so the score is accurate).
    """
    score_violations = 0
    report_count = 0

    for p in d.paragraphs:
        spec = BRAND.get(p.style.name)
        if spec is None:
            continue
        for run in p.runs:
            if not run.text.strip():
                continue

            # Font face
            if run.font.name and run.font.name != spec["font"]:
                score_violations += 1
                if report_count < 8:
                    report_count += 1
                    findings.append({
                        "tier": "important",
                        "issue": f"Run-level font override in '{p.style.name}': '{run.font.name}' (expected '{spec['font']}')",
                        "fix": "Remove the explicit run.font.name assignment — let the paragraph style control it.",
                    })

            # Font size — exact match required
            if run.font.size is not None:
                pt = _pt(run.font.size)
                if pt is not None and pt != spec["pt"]:
                    score_violations += 1
                    if report_count < 8:
                        report_count += 1
                        findings.append({
                            "tier": "important",
                            "issue": f"Run-level size override in '{p.style.name}': {pt}pt (expected {spec['pt']}pt exactly)",
                            "fix": "Remove the explicit run.font.size assignment — let the paragraph style control it.",
                        })

            # Font color — must be white
            if run.font.color and run.font.color.type is not None:
                try:
                    rgb = str(run.font.color.rgb).upper().lstrip("#")
                    if rgb != spec["color"]:
                        score_violations += 1
                        if report_count < 8:
                            report_count += 1
                            findings.append({
                                "tier": "important",
                                "issue": f"Run-level color override in '{p.style.name}': #{rgb} (expected #{spec['color']})",
                                "fix": "Remove the explicit run.font.color.rgb assignment — let the paragraph style control it.",
                            })
                except Exception:
                    pass

    if score_violations == 0:
        return 5
    if score_violations <= 2:
        return 3
    if score_violations <= 5:
        return 2
    return 0


def score(rfp_id: str) -> JudgeResult:
    from docx import Document

    path = technical_docx_path(rfp_id)
    findings = []
    if not path.exists():
        return JudgeResult(
            judge_id="formatting_alignment",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict=band(0.0),
            findings=[{"tier": "critical", "issue": f"{path.name} missing", "fix": "Run render_proposal.py first."}],
        )

    d = Document(str(path))

    # 1. Alignment consistency on body paragraphs (Normal style)
    body_alignments = Counter()
    for p in d.paragraphs:
        if p.style.name == "Normal" and p.text.strip():
            body_alignments[p.alignment] += 1
    top_align_share = max(body_alignments.values()) / sum(body_alignments.values()) if body_alignments else 1.0
    align_score = 5 if top_align_share >= 0.95 else (3 if top_align_share >= 0.8 else 1)
    if align_score < 5:
        findings.append({"tier": "suggestion",
                         "issue": f"Body alignment mixed: {dict(body_alignments)}",
                         "fix": "Set Normal style alignment to one of left/justify; apply consistently."})

    # 2. Line spacing per style — penalise None on Normal (means default, OK) but require consistency
    style_line_spacing = {}
    for sn in BRAND:
        try:
            ls = d.styles[sn].paragraph_format.line_spacing
            style_line_spacing[sn] = ls
        except KeyError:
            style_line_spacing[sn] = None
    distinct_ls = {v for v in style_line_spacing.values() if v is not None}
    ls_score = 5 if len(distinct_ls) <= 1 else (3 if len(distinct_ls) == 2 else 1)

    # 3. Paragraph spacing — body should have non-zero space_after for readability
    try:
        normal_sa = d.styles["Normal"].paragraph_format.space_after
        if normal_sa is None or _pt(normal_sa) == 0:
            para_spacing_score = 3
            findings.append({"tier": "suggestion",
                             "issue": "Body paragraph_format.space_after is 0 — reads dense",
                             "fix": "Set styles['Normal'].paragraph_format.space_after = Pt(6) in build_templates.py."})
        else:
            para_spacing_score = 5
    except KeyError:
        para_spacing_score = 0

    # 4-7. Font face / size / weight / color per style
    font_face_score = 5
    font_size_score = 5
    font_weight_score = 5
    font_color_score = 5
    for style_name, spec in BRAND.items():
        try:
            st = d.styles[style_name]
            f = st.font
        except KeyError:
            continue

        # face
        if f.name != spec["font"]:
            font_face_score = 0
            findings.append({"tier": "important",
                             "issue": f"{style_name} font is '{f.name}', expected '{spec['font']}' (exact)",
                             "fix": f"Set styles['{style_name}'].font.name = '{spec['font']}' in build_templates.py."})
        # size — exact match required
        pt = _pt(f.size)
        if pt is None:
            font_size_score = 0
            findings.append({"tier": "important",
                             "issue": f"{style_name} has no explicit size set (expected {spec['pt']}pt exactly)",
                             "fix": f"Set styles['{style_name}'].font.size = Pt({spec['pt']})."})
        elif pt != spec["pt"]:
            font_size_score = 0
            findings.append({"tier": "important",
                             "issue": f"{style_name} size is {pt}pt, expected {spec['pt']}pt exactly",
                             "fix": f"Set styles['{style_name}'].font.size = Pt({spec['pt']})."})
        # bold
        if spec.get("bold") and not f.bold:
            font_weight_score = 0
            findings.append({"tier": "important",
                             "issue": f"{style_name} is not bold",
                             "fix": f"Set styles['{style_name}'].font.bold = True."})
        # color — white required on all styles
        rgb = f.color.rgb if f.color else None
        if rgb is None or str(rgb).upper().lstrip("#") != spec["color"]:
            font_color_score = 0
            findings.append({"tier": "important",
                             "issue": f"{style_name} color is {'#' + str(rgb) if rgb else 'unset'}, expected #{spec['color']} (white)",
                             "fix": f"Set styles['{style_name}'].font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)."})

    # 8. List formatting — penalise hand-typed bullets in body paragraphs
    hand_bullet = sum(1 for p in d.paragraphs
                      if p.style.name == "Normal" and p.text.strip().startswith(("•", "■", "▸", "*")))
    list_score = 5 if hand_bullet == 0 else (3 if hand_bullet <= 5 else 1)
    if hand_bullet > 0:
        findings.append({"tier": "suggestion",
                         "issue": f"{hand_bullet} body paragraph(s) start with hand-typed bullet glyphs",
                         "fix": "Use d.add_paragraph(text, style='List Bullet') instead of typed •/■/▸."})

    # 9. Hyphenation / widows-orphans — can't detect visually from XML reliably; default 4
    widows_score = 4

    # 10. Page-break placement — too many is bad, zero is also bad (no section breaks at all)
    from docx.oxml.ns import qn
    pgbreaks = sum(
        1 for p in d.paragraphs for r in p.runs
        for br in r.element.findall('.//' + qn('w:br'))
        if br.get(qn('w:type')) == 'page'
    )
    pb_score = 5 if 1 <= pgbreaks <= 6 else (3 if pgbreaks <= 10 else 1)

    # 11. Table alignment — n/a if no tables; give 3 (neutral)
    table_score = 3 if len(d.tables) == 0 else 4

    # 12. Run-level overrides — catches inline font/size/color that bypass style declarations
    run_override_score = _check_run_overrides(d, findings)

    dim_scores = {
        "paragraph_alignment_consistency": align_score,
        "line_spacing_consistency": ls_score,
        "paragraph_spacing": para_spacing_score,
        "font_face_declared": font_face_score,
        "font_size_hierarchy": font_size_score,
        "font_weight_bold_usage": font_weight_score,
        "font_color": font_color_score,
        "run_level_overrides": run_override_score,
        "list_formatting": list_score,
        "hyphenation_widows_orphans": widows_score,
        "page_break_placement": pb_score,
        "table_alignment": table_score,
    }
    weighted = compute_weighted_total(dim_scores, WEIGHTS)
    return JudgeResult(
        judge_id="formatting_alignment",
        dim_scores=dim_scores,
        weighted_total=weighted,
        verdict=band(weighted),
        findings=findings,
    )
