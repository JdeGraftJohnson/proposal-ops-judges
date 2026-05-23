"""Judge base — shared contract + artifact-loading helpers.

Every deterministic judge module exports `score(rfp_id: str) -> JudgeResult`.
The orchestrator and CLI consume the same JudgeResult shape.
"""
from __future__ import annotations
import datetime
import json
from dataclasses import dataclass, field, asdict
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data"
CFG = REPO / "config"
OUT = REPO / "out"


@dataclass
class JudgeResult:
    judge_id: str
    dim_scores: dict
    weighted_total: float
    verdict: str
    findings: list = field(default_factory=list)
    measured_at: str = ""
    notes: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        if not d.get("measured_at"):
            d["measured_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        return d


# Verdict bands shared across rubrics (0–5 weighted_total).
VERDICT_BANDS = [
    (4.2, "Submit as-is"),
    (3.5, "Strong; tighten"),
    (2.5, "Needs rework"),
    (0.0, "Do not submit"),
]


def band(weighted_total: float) -> str:
    for thresh, label in VERDICT_BANDS:
        if weighted_total >= thresh:
            return label
    return "Do not submit"


def load_yaml(p: Path) -> dict:
    return yaml.safe_load(p.read_text()) if p.exists() else {}


def load_rfp(rfp_id: str) -> dict:
    return load_yaml(DATA / "rfp_structures" / f"{rfp_id}.yml")


def load_client() -> dict:
    return load_yaml(CFG / "client_profiles" / "cyfi.yml")


def rfp_out_dir(rfp_id: str) -> Path:
    return OUT / rfp_id


def judges_dir(rfp_id: str) -> Path:
    d = OUT / rfp_id / "judges"
    d.mkdir(parents=True, exist_ok=True)
    return d


def technical_docx_path(rfp_id: str) -> Path:
    return OUT / rfp_id / "Cyfi_Technical_Proposal.docx"


def pricing_docx_path(rfp_id: str) -> Path:
    return OUT / rfp_id / "Cyfi_Pricing_Proposal.docx"


def attachments_dir(rfp_id: str) -> Path:
    return OUT / rfp_id / "attachments"


def compliance_matrix_path(rfp_id: str) -> Path:
    return OUT / rfp_id / "compliance_matrix.json"


def load_compliance_matrix(rfp_id: str) -> dict:
    p = compliance_matrix_path(rfp_id)
    return json.loads(p.read_text()) if p.exists() else {"requirements": []}


_H2_MARKER = "\x00H2\x00"  # injected before each Heading-1/2 paragraph
_H3_MARKER = "\x00H3\x00"  # injected before each Heading-3 paragraph
_ANY_HEADING = (_H2_MARKER, _H3_MARKER)

def extract_docx_text(path: Path) -> str:
    """Return joined paragraph text from a .docx.

    Heading paragraphs are prefixed with _H2_MARKER (H1/H2) or _H3_MARKER (H3) so that
    section_length._find_section can split on actual heading boundaries rather than
    using a char-count cap or ALL-CAPS heuristic.
    """
    if not path.exists():
        return ""
    from docx import Document
    d = Document(str(path))
    lines = []
    for p in d.paragraphs:
        style = (p.style.name or "").lower()
        if "heading 1" in style or "heading 2" in style:
            lines.append(f"{_H2_MARKER}{p.text}")
        elif "heading 3" in style:
            lines.append(f"{_H3_MARKER}{p.text}")
        else:
            lines.append(p.text)
    return "\n".join(lines)


def compute_weighted_total(dim_scores: dict, weights: dict) -> float:
    """Sum dim_score × weight. Caps each dim at 5; clamps total to [0, 5]."""
    total = 0.0
    for k, w in weights.items():
        s = min(5, max(0, dim_scores.get(k, 0)))
        total += s * w
    return round(min(5.0, max(0.0, total)), 2)
