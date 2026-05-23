"""styling — deterministic re-implementation of styling-judge rubric.

Measures: page geometry, semantic heading hierarchy, brand fonts declared, brand color,
cover image presence, ASCII-divider count, page-break count, unresolved markers.
"""
from __future__ import annotations
import re
from collections import Counter
from pathlib import Path

from .base import (
    JudgeResult, band, compute_weighted_total, REPO,
    technical_docx_path, pricing_docx_path, extract_docx_text,
)

ASSETS = REPO / "assets"

WEIGHTS = {
    "page_geometry": 0.10,
    "semantic_heading_hierarchy": 0.10,
    "brand_fonts": 0.10,
    "brand_color": 0.10,
    "cover_image_integrity": 0.20,   # replaces cover_page (0.10); doubled weight — background must be correct
    "section_dividers": 0.05,
    "page_breaks": 0.10,
    "tables": 0.10,
    "letter_of_submittal": 0.05,
    "no_unresolved_markers": 0.10,
}

BRAND_COLOR_HEX = "FFFFFF"  # all text is white over the dark background
TOKEN_RE = re.compile(r"\{\{[^}]+\}\}|\[\[[^\]]+\]\]")


def _check_cover_image_integrity(docx_path: Path) -> tuple[int, list]:
    """Verify the full-page header background image is present and matches the reference.

    Inspects word/_rels/header1.xml.rels inside the DOCX ZIP, extracts the first image
    relationship, and compares bytes against assets/cover_reference.sha256.  Falls back to
    a Pillow pixel-diff when hashes differ (handles minor re-encoding).

    Returns (score_0_5, findings).
    """
    import zipfile
    import hashlib as _hl
    import io

    findings = []

    ref_hash_path = ASSETS / "cover_reference.sha256"
    if not ref_hash_path.exists():
        return 3, [{"tier": "suggestion",
                    "issue": "cover_reference.sha256 not found — integrity check skipped",
                    "fix": "Run: python scripts/create_base_branded.py"}]

    ref_hash = ref_hash_path.read_text().strip()

    if not docx_path.exists():
        return 0, [{"tier": "critical", "issue": f"{docx_path.name} missing",
                    "fix": "Run render_proposal.py first."}]

    try:
        with zipfile.ZipFile(str(docx_path), "r") as z:
            names = z.namelist()

            rels_path = "word/_rels/header1.xml.rels"
            if rels_path not in names:
                findings.append({
                    "tier": "critical",
                    "issue": "No header1.xml.rels — full-page background image is missing from template",
                    "fix": "Run scripts/create_base_branded.py then scripts/build_templates.py",
                })
                return 0, findings

            from lxml import etree as _et
            rels = _et.fromstring(z.read(rels_path))
            NS_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"

            img_bytes = None
            for rel in rels.findall(f"{{{NS_RELS}}}Relationship"):
                if "image" in rel.get("Type", "").lower():
                    target = rel.get("Target", "")
                    img_zip_path = f"word/{target}" if not target.startswith("/") else target.lstrip("/")
                    if img_zip_path in names:
                        img_bytes = z.read(img_zip_path)
                        break

            if img_bytes is None:
                findings.append({
                    "tier": "critical",
                    "issue": "Header exists but contains no image — background was removed or template regenerated without create_base_branded.py",
                    "fix": "Run scripts/create_base_branded.py then scripts/build_templates.py",
                })
                return 0, findings

            actual_hash = _hl.sha256(img_bytes).hexdigest()
            if actual_hash == ref_hash:
                return 5, findings

            # Hash mismatch — try perceptual comparison via Pillow
            try:
                from PIL import Image as _PIL, ImageChops as _IC
                ref_src = ASSETS / "cyfi_proposal_cover.png"
                if ref_src.exists():
                    ref_img = _PIL.open(str(ref_src)).convert("RGB")
                    actual_img = _PIL.open(io.BytesIO(img_bytes)).convert("RGB")
                    actual_resized = actual_img.resize(ref_img.size, _PIL.LANCZOS)
                    diff = _IC.difference(ref_img, actual_resized)
                    max_diff = max(diff.getextrema()[c][1] for c in range(3))
                    if max_diff <= 10:
                        return 5, findings   # Same image, minor re-encoding
            except Exception:
                pass

            findings.append({
                "tier": "critical",
                "issue": "Cover background image does not match reference — wrong image embedded in header",
                "fix": "Run scripts/create_base_branded.py then scripts/build_templates.py to restore cyfi_proposal_cover.png",
            })
            return 0, findings

    except Exception as exc:
        findings.append({"tier": "critical", "issue": f"Could not inspect DOCX header: {exc}",
                         "fix": "Verify DOCX is not corrupted."})
        return 0, findings


def _score_docx(path: Path) -> tuple[dict, list]:
    from docx import Document
    from docx.oxml.ns import qn

    if not path.exists():
        return ({k: 0 for k in WEIGHTS}, [{"tier": "critical", "issue": f"{path.name} missing", "fix": "Run render_proposal.py first."}])

    d = Document(str(path))
    s = d.sections[0]
    pw, ph = s.page_width.inches, s.page_height.inches
    margins = (s.top_margin.inches, s.left_margin.inches)

    style_counts = Counter(p.style.name for p in d.paragraphs)
    h_total = style_counts.get("Heading 1", 0) + style_counts.get("Heading 2", 0) + style_counts.get("Heading 3", 0)

    fonts = set()
    for p in d.paragraphs:
        if p.style.font.name:
            fonts.add(p.style.font.name)
        for r in p.runs:
            if r.font.name:
                fonts.add(r.font.name)

    # Brand color (white) on all styled elements
    has_brand_color = True
    for style_name in ("Heading 1", "Heading 2", "Heading 3", "Normal"):
        try:
            st = d.styles[style_name]
            rgb = st.font.color.rgb if st.font and st.font.color else None
            if rgb is None or str(rgb).upper().lstrip("#") != BRAND_COLOR_HEX:
                has_brand_color = False
                break
        except KeyError:
            has_brand_color = False
            break

    ascii_div = sum(
        1 for p in d.paragraphs
        if p.text.strip() and all(c in "─-—=*_" for c in p.text.strip())
    )

    pgbreaks = sum(
        1 for p in d.paragraphs for r in p.runs
        for br in r.element.findall('.//' + qn('w:br'))
        if br.get(qn('w:type')) == 'page'
    )

    tables_count = len(d.tables)

    # Letter of submittal detection — heuristic: heading text contains "Letter of Submittal" OR salutation phrase
    text = extract_docx_text(path)
    has_letter = bool(re.search(r"letter of submittal|dear\s+\w+", text, re.I))

    unresolved = len(TOKEN_RE.findall(text))

    findings = []

    # Scoring
    page_geom = 5 if (pw, ph) == (8.5, 11.0) and margins[0] >= 1.0 and margins[1] >= 1.0 else (
        3 if (pw, ph) == (8.5, 11.0) else 2
    )
    if page_geom < 5:
        findings.append({"tier": "important", "issue": f"Page geometry {pw}x{ph} margins T={margins[0]}/L={margins[1]}",
                         "fix": "Set page_width=Inches(8.5), page_height=Inches(11.0), margins=Inches(1.0) in build_templates.py base_doc()."})

    heading_score = 5 if h_total >= 5 else (3 if h_total >= 2 else 0)
    if heading_score < 5:
        findings.append({"tier": "important", "issue": "Few or no semantic Heading 1/2/3 styles applied",
                         "fix": "Use Word's built-in Heading styles via add_paragraph(text, style='Heading N')."})

    brand_fonts = 5 if ("Aptos Display" in fonts and "Roboto" in fonts) else (3 if fonts else 0)
    if brand_fonts < 5:
        findings.append({"tier": "important", "issue": f"Brand fonts not declared (found: {sorted(fonts) or 'default'})",
                         "fix": "Declare Aptos Display on Heading styles and Roboto on Normal."})

    brand_color = 5 if has_brand_color else 0
    if not has_brand_color:
        findings.append({"tier": "important", "issue": "Not all styles have white font color — text will be invisible or wrong on dark background",
                         "fix": "Set font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF) on Heading 1/2/3 and Normal in build_templates.py."})

    cover_integrity_score, cover_findings = _check_cover_image_integrity(path)
    findings.extend(cover_findings)

    section_dividers = 5 if ascii_div == 0 else max(0, 5 - ascii_div)
    if ascii_div > 0:
        findings.append({"tier": "important", "issue": f"{ascii_div} ASCII '─────' divider paragraph(s) — amateur tell",
                         "fix": "Replace divider(d) calls with empty paragraphs or paragraph spacing."})

    page_breaks_score = 5 if pgbreaks <= 5 else (3 if pgbreaks <= 10 else 1)
    if pgbreaks > 5:
        findings.append({"tier": "suggestion", "issue": f"{pgbreaks} page breaks — likely excessive",
                         "fix": "Only call add_page_break() before major sections 1–5."})

    tables_score = 5 if tables_count >= 1 else 3   # zero tables is OK; tables score bonus
    letter_score = 5 if has_letter else 0
    if not has_letter:
        findings.append({"tier": "important", "issue": "No Letter of Submittal section detected",
                         "fix": "Add a 'Letter of Submittal' Heading 2 section to the template."})

    no_unresolved = 5 if unresolved == 0 else max(0, 5 - unresolved)

    return ({
        "page_geometry": page_geom,
        "semantic_heading_hierarchy": heading_score,
        "brand_fonts": brand_fonts,
        "brand_color": brand_color,
        "cover_image_integrity": cover_integrity_score,
        "section_dividers": section_dividers,
        "page_breaks": page_breaks_score,
        "tables": tables_score,
        "letter_of_submittal": letter_score,
        "no_unresolved_markers": no_unresolved,
    }, findings)


def score(rfp_id: str) -> JudgeResult:
    # Score the technical proposal (primary surface).
    dim_scores, findings = _score_docx(technical_docx_path(rfp_id))
    weighted = compute_weighted_total(dim_scores, WEIGHTS)
    return JudgeResult(
        judge_id="styling",
        dim_scores=dim_scores,
        weighted_total=weighted,
        verdict=band(weighted),
        findings=findings,
    )
