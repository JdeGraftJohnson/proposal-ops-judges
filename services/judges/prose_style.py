"""prose_style — deterministic enforcement of the CyFi output style guides.

Detects the anti-patterns explicitly named in claude_proposal_output_styles/:
- Capability laundry lists
- Hollow openers
- Passive methodology sentences
- Unanchored superlatives
- Transition filler phrases
- Hedge language
- Missing evidence anchors (capability claim without named person)
- Generic mission/values language with no structural anchor

Also measures:
- Active voice ratio (we/our + active verb vs. passive constructions)
- Story signals in strategic sections (exec summary / cover letter must reference a prior outcome)

References: claude_proposal_output_styles/01_precise_authoritative.md,
            02_mission_aligned_contextual.md, 03_strategic_integrated.md
"""
from __future__ import annotations
import re
from pathlib import Path

from .base import (
    JudgeResult, band, compute_weighted_total,
    technical_docx_path, extract_docx_text, load_rfp,
)

WEIGHTS = {
    "no_anti_patterns": 0.40,
    "evidence_anchors": 0.30,
    "active_voice_ratio": 0.20,
    "no_hedge_language": 0.10,
}

# ---------------------------------------------------------------------------
# Anti-pattern regexes (from the three style guides)
# ---------------------------------------------------------------------------

ANTI_PATTERNS = {
    "capability_laundry_list": re.compile(
        r"\b(?:expertise|experience|capabilities?|knowledge|proficiency)\s+in\s+"
        r"[^.]{0,40}(?:,\s*[^,.]{5,40}){2,}",
        re.I,
    ),
    "hollow_opener": re.compile(
        r"\b(?:Cy[Ff]i|we|our\s+firm|our\s+company|our\s+team)\s+(?:is|are)\s+"
        r"(?:a\s+)?(?:dynamic|innovative|dedicated|committed|passionate|proud|excited|pleased|"
        r"privileged|uniquely\s+positioned|well.positioned|a\s+trusted|an?\s+established)",
        re.I,
    ),
    "passive_methodology": re.compile(
        r"\b(?:will\s+be\s+(?:conducted|performed|completed|delivered|provided|assessed|"
        r"reviewed|documented|developed|implemented|presented)|has\s+been\s+designed\s+to|"
        r"are\s+being\s+(?:developed|reviewed|assessed))",
        re.I,
    ),
    "unanchored_superlative": re.compile(
        r"\b(?:world[- ]class|best[- ]in[- ]class|industry[- ]leading|"
        r"state[- ]of[- ]the[- ]art|cutting[- ]edge|next[- ]generation|"
        r"superior\s+(?:outcomes?|results?|performance)|proven\s+methodology|"
        r"unparalleled|unmatched|second\s+to\s+none)",
        re.I,
    ),
    "transition_filler": re.compile(
        r"\b(?:furthermore[,;]|it\s+is\s+worth\s+noting\s+that|"
        r"in\s+addition\s+to\s+the\s+(?:above|foregoing)|"
        r"(?:Cy[Ff]i|we)\s+(?:is|are)\s+pleased\s+to\s+(?:offer|present|submit|provide)|"
        r"(?:Cy[Ff]i|we)\s+(?:looks?|look)\s+forward\s+to|"
        r"as\s+previously\s+(?:mentioned|noted|stated))",
        re.I,
    ),
    "performative_values": re.compile(
        r"\b(?:deeply\s+committed\s+to|passionate\s+about|"
        r"(?:Cy[Ff]i|we)\s+(?:values?|believes?|understands?)\s+(?:in\s+)?(?:the\s+importance\s+of|"
        r"diversity|equity|inclusion|community)|dedicated\s+to\s+(?:excellence|quality|service))",
        re.I,
    ),
    "credential_dump": re.compile(
        r"(?:CISSP|PMP|CISA|CISM|CEH|CCSP|CompTIA|ISO\s*\d+|FedRAMP|CMMC)"
        r"(?:\s*[,/]\s*(?:CISSP|PMP|CISA|CISM|CEH|CCSP|CompTIA|ISO\s*\d+)){2,}",
        re.I,
    ),
}

# Hedge language — separate from anti-patterns (its own dimension)
HEDGE_PATTERNS = re.compile(
    r"\b(?:we\s+believe\s+(?:our|we|that)|we\s+hope\s+to|"
    r"we\s+(?:are\s+)?confident\s+(?:that\s+)?we\s+(?:can|will)|"
    r"we\s+(?:are\s+)?(?:well.positioned|uniquely\s+positioned)\s+to|"
    r"if\s+(?:selected|awarded),?\s+(?:Cy[Ff]i|we)\s+will|"
    r"we\s+look\s+forward\s+to\s+(?:the\s+opportunity|working|partnering))",
    re.I,
)

# Evidence anchor detection — capability claim near a name
# "expertise/experience in X" should be within 200 chars of a proper name (two capitalized words)
CAPABILITY_CLAIM_RE = re.compile(
    r"\b(?:expertise|experience|proficiency|track\s+record|deep\s+knowledge)\s+(?:in|with)\b",
    re.I,
)
PROPER_NAME_RE = re.compile(r"\b[A-Z][a-z]{2,}\s+[A-Z][a-z]{2,}\b")

# Passive constructions for active voice ratio
PASSIVE_RE = re.compile(
    r"\b(?:will\s+be|(?:is|are|was|were)\s+(?:being\s+)?(?:conducted|performed|completed|"
    r"developed|delivered|reviewed|assessed|documented|provided|presented|built|created|"
    r"established|managed|handled|addressed|implemented))\b",
    re.I,
)
ACTIVE_FIRST_PERSON_RE = re.compile(r"\b(?:We|Our\s+team|CyFi|The\s+team)\s+\w+(?:ed|s|)\b", re.I)

# Story signal — exec summary / cover letter should contain at least one specific client outcome
# Heuristic: past tense verb after a client-type reference within the same sentence
STORY_SIGNAL_RE = re.compile(
    r"\b(?:when|after|during|following)\s+[^.]{5,60}\s+(?:engaged?|worked?|delivered?|"
    r"led?|built?|produced?|completed?|managed?|reduced?|improved?|cleared?)",
    re.I,
)

# Strategic sections that REQUIRE story signals
STRATEGIC_SECTION_KEYWORDS = re.compile(
    r"cover\s+letter|executive\s+summary|letter\s+of\s+submittal|management\s+approach",
    re.I,
)


def _sentences(text: str) -> list[str]:
    """Split text into sentences."""
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if len(s.strip()) > 20]


def _score_no_anti_patterns(text: str) -> tuple[float, list[str]]:
    """Count anti-pattern hits; penalize per hit, cap at 0."""
    hits = []
    for name, pattern in ANTI_PATTERNS.items():
        matches = pattern.findall(text)
        for m in matches[:3]:  # cap at 3 per pattern type
            hits.append((name, str(m)[:80]))

    if not hits:
        return 5.0, []

    # Score: start at 5, deduct 0.5 per hit, floor at 0
    score = max(0.0, round(5.0 - len(hits) * 0.5, 2))
    findings = [f"[{name}] {snippet}" for name, snippet in hits]
    return score, findings


def _score_evidence_anchors(text: str) -> tuple[float, list[str]]:
    """Check that capability claims are anchored to a named person within nearby text."""
    claim_positions = [m.start() for m in CAPABILITY_CLAIM_RE.finditer(text)]
    if not claim_positions:
        return 5.0, []  # no capability claims to check

    unanchored = 0
    anchored = 0
    for pos in claim_positions:
        window = text[max(0, pos - 150): pos + 250]
        if PROPER_NAME_RE.search(window):
            anchored += 1
        else:
            unanchored += 1

    total = anchored + unanchored
    score = round(5.0 * anchored / total, 2)
    findings = []
    if unanchored:
        findings.append(
            f"{unanchored}/{total} capability claim(s) lack a named-person evidence anchor "
            f"(e.g., 'Salman Rizvi, CISSP/PMP, has led X...')"
        )
    return score, findings


def _score_active_voice(text: str) -> tuple[float, list[str]]:
    """Ratio of active first-person constructions to passive methodology constructions."""
    passive_count = len(PASSIVE_RE.findall(text))
    active_count = len(ACTIVE_FIRST_PERSON_RE.findall(text))

    if passive_count == 0 and active_count == 0:
        return 5.0, []

    total = passive_count + active_count
    active_ratio = active_count / total if total else 1.0
    score = round(min(5.0, active_ratio * 5.0), 2)
    findings = []
    if passive_count > active_count:
        findings.append(
            f"Passive constructions ({passive_count}) exceed active ({active_count}). "
            f"Replace 'will be conducted' with 'CyFi conducts', 'will be delivered' with 'we deliver'."
        )
    return score, findings


def _score_no_hedge_language(text: str) -> tuple[float, list[str]]:
    """Hedge language count; each hit deducts from 5."""
    hedge_hits = HEDGE_PATTERNS.findall(text)
    if not hedge_hits:
        return 5.0, []
    score = max(0.0, round(5.0 - len(hedge_hits) * 1.0, 2))
    snippets = [str(h)[:60] for h in hedge_hits[:3]]
    return score, [f"Hedge phrase: '{s}'" for s in snippets]


def score(rfp_id: str) -> JudgeResult:
    rfp = load_rfp(rfp_id)
    if not rfp:
        return JudgeResult(
            judge_id="prose_style",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="error",
            findings=[{"tier": "critical",
                       "issue": f"data/rfp_structures/{rfp_id}.yml not found",
                       "fix": "Add RFP structure file."}],
        )

    text = extract_docx_text(technical_docx_path(rfp_id))
    if not text or len(text) < 100:
        return JudgeResult(
            judge_id="prose_style",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="error",
            findings=[{"tier": "critical",
                       "issue": "Technical DOCX missing or empty",
                       "fix": "Run render_proposal.py or section_optimizer.py first."}],
        )

    findings = []

    ap_score, ap_findings = _score_no_anti_patterns(text)
    for f in ap_findings:
        findings.append({
            "tier": "important",
            "issue": f"Anti-pattern: {f}",
            "fix": "See claude_proposal_output_styles/01_precise_authoritative.md — Anti-patterns section.",
        })

    ea_score, ea_findings = _score_evidence_anchors(text)
    for f in ea_findings:
        findings.append({
            "tier": "important",
            "issue": f,
            "fix": "Follow Evidence Anchor rule: 'Name, CERT, delivered X for [Client] — outcome in Y days.'",
        })

    av_score, av_findings = _score_active_voice(text)
    for f in av_findings:
        findings.append({
            "tier": "suggestion",
            "issue": f,
            "fix": "Active voice: 'Salman Rizvi assessed' not 'An assessment was conducted by.'",
        })

    hedge_score, hedge_findings = _score_no_hedge_language(text)
    for f in hedge_findings:
        findings.append({
            "tier": "important",
            "issue": f,
            "fix": "Cut hedge language. 'CyFi delivers X' not 'We believe we can deliver X.'",
        })

    # Bonus check: strategic sections must contain at least one story signal
    if STRATEGIC_SECTION_KEYWORDS.search(text[:2000]):
        if not STORY_SIGNAL_RE.search(text):
            findings.append({
                "tier": "important",
                "issue": "Executive summary / cover letter has no story signal (no specific prior outcome referenced)",
                "fix": "Add a Transformation Story signal: 'When [client type] faced [challenge], CyFi delivered [metric] in [timeline].'",
            })

    total_anti = len([f for f in findings if "Anti-pattern" in f.get("issue", "")])
    dim_scores = {
        "no_anti_patterns": ap_score,
        "evidence_anchors": ea_score,
        "active_voice_ratio": av_score,
        "no_hedge_language": hedge_score,
    }
    weighted = compute_weighted_total(dim_scores, WEIGHTS)
    return JudgeResult(
        judge_id="prose_style",
        dim_scores=dim_scores,
        weighted_total=weighted,
        verdict=band(weighted),
        findings=findings,
        notes=(f"anti_patterns={total_anti} "
               f"ap_score={ap_score} ea_score={ea_score} "
               f"av_score={av_score} hedge_score={hedge_score}"),
    )
