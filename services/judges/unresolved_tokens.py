"""unresolved_tokens — regex count of {{...}} / [[unfilled]] markers in rendered DOCX."""
from __future__ import annotations
import re
from .base import JudgeResult, band, extract_docx_text, technical_docx_path, pricing_docx_path

TOKEN_RE = re.compile(r"\{\{[^}]+\}\}|\[\[[^\]]+\]\]")


def score(rfp_id: str) -> JudgeResult:
    findings = []
    counts = {}
    for label, path in (("technical", technical_docx_path(rfp_id)),
                        ("pricing", pricing_docx_path(rfp_id))):
        text = extract_docx_text(path)
        tokens = TOKEN_RE.findall(text)
        counts[label] = len(tokens)
        if tokens:
            for t in sorted(set(tokens))[:10]:
                findings.append({
                    "tier": "critical",
                    "issue": f"Unresolved token in {label} DOCX: {t}",
                    "fix": f"Provide a value for the token in config/client_profiles/cyfi.yml or in the RFP structure / category manifest.",
                })

    total_unresolved = counts.get("technical", 0) + counts.get("pricing", 0)
    if total_unresolved == 0:
        dim_score = 5
    elif total_unresolved <= 2:
        dim_score = 3
    else:
        dim_score = 0

    return JudgeResult(
        judge_id="unresolved_tokens",
        dim_scores={
            "technical_unresolved": counts.get("technical", 0),
            "pricing_unresolved": counts.get("pricing", 0),
            "score_0_5": dim_score,
        },
        weighted_total=float(dim_score),
        verdict=band(dim_score),
        findings=findings,
    )
