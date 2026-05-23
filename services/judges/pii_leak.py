"""pii_leak — scan repo data + rendered DOCX for PII leakage.

Critical gate: a single personal email / phone / SSN in a rendered proposal or stored YAML
is a hard fail. This judge contributes to the composite verdict pessimistically — any leak
drops weighted_total to 0.
"""
from __future__ import annotations
from pathlib import Path

from .base import (
    JudgeResult, band, compute_weighted_total,
    DATA, technical_docx_path, pricing_docx_path, extract_docx_text,
)

# Reuse the redaction regexes from services.redact_pii — single source of truth
from services.redact_pii import (
    EMAIL_RE, PHONE_RE, SSN_RE, ADDRESS_RE, APT_RE, DOB_RE,
    LINKEDIN_HANDLE_RE, _is_personal_email,
)
from .base import load_client
import re as _re


def _normalize_phone(s: str) -> str:
    """Strip punctuation so '555-123-4567' and '(555) 123-4567' compare equal."""
    return _re.sub(r"\D", "", s)


def _firm_phone_allowlist() -> set[str]:
    """Cyfi firm phone is professional contact — never a PII leak."""
    client = load_client() or {}
    contact = client.get("contact", {}) or {}
    allow = set()
    for k in ("phone", "fax", "alt_phone"):
        v = contact.get(k)
        if v:
            allow.add(_normalize_phone(v))
    return allow

WEIGHTS = {
    "no_pii_in_docx": 0.40,
    "no_pii_in_yamls": 0.40,
    "no_real_name_in_data": 0.20,
}

# Scan these data subdirs — they're the most likely places for stored PII to slip in
SCAN_DIRS = ["key_personnel", "wmbe_partners", "past_performance", "boilerplate"]


def _count_pii(text: str, firm_phones: set[str] | None = None) -> dict[str, int]:
    counts = {"personal_email": 0, "phone": 0, "ssn": 0, "street_address": 0,
              "apt_unit": 0, "dob": 0, "linkedin_handle": 0}
    if not text:
        return counts
    firm_phones = firm_phones or set()
    for m in EMAIL_RE.finditer(text):
        if _is_personal_email(m.group(0)):
            counts["personal_email"] += 1
    for m in PHONE_RE.finditer(text):
        if _normalize_phone(m.group(0)) not in firm_phones:
            counts["phone"] += 1
    counts["ssn"] = len(SSN_RE.findall(text))
    counts["street_address"] = len(ADDRESS_RE.findall(text))
    counts["apt_unit"] = len(APT_RE.findall(text))
    counts["dob"] = len(DOB_RE.findall(text))
    counts["linkedin_handle"] = len(LINKEDIN_HANDLE_RE.findall(text))
    return counts


def score(rfp_id: str) -> JudgeResult:
    findings = []
    firm_phones = _firm_phone_allowlist()

    # 1. Scan rendered DOCX (technical + pricing)
    docx_total = {"personal_email": 0, "phone": 0, "ssn": 0, "street_address": 0,
                  "apt_unit": 0, "dob": 0, "linkedin_handle": 0}
    for label, path in (("technical", technical_docx_path(rfp_id)),
                        ("pricing", pricing_docx_path(rfp_id))):
        if not path.exists():
            continue
        text = extract_docx_text(path)
        c = _count_pii(text, firm_phones)
        for k, v in c.items():
            docx_total[k] += v
            if v:
                findings.append({
                    "tier": "critical",
                    "issue": f"PII leak in {label} DOCX: {v}× {k}",
                    "fix": f"Sanitise the source data — likely a key_personnel YAML or boilerplate file leaked {k} into the template.",
                })
    docx_pii_count = sum(docx_total.values())
    no_pii_docx = 5 if docx_pii_count == 0 else 0

    # 2. Scan stored YAMLs + boilerplate
    yaml_total = {"personal_email": 0, "phone": 0, "ssn": 0, "street_address": 0,
                  "apt_unit": 0, "dob": 0, "linkedin_handle": 0}
    for sub in SCAN_DIRS:
        d = DATA / sub
        if not d.exists():
            continue
        for f in d.rglob("*"):
            if f.is_file() and f.suffix.lower() in (".yml", ".yaml", ".txt", ".md"):
                try:
                    text = f.read_text()
                except UnicodeDecodeError:
                    continue
                c = _count_pii(text, firm_phones)
                for k, v in c.items():
                    yaml_total[k] += v
                    if v:
                        findings.append({
                            "tier": "critical",
                            "issue": f"PII leak in {f.relative_to(DATA)}: {v}× {k}",
                            "fix": f"Run services/redact_pii.py on the offending field before committing.",
                        })
    yaml_pii_count = sum(yaml_total.values())
    no_pii_yaml = 5 if yaml_pii_count == 0 else 0

    # 3. Real-name pseudonymization gate — names from personnel_key.yml must NOT appear in
    #    data/key_personnel/*.yml (they belong only in the gitignored key file).
    no_real_name = 5
    real_name_violations = 0
    from .base import CFG, DATA as _DATA
    import yaml as _yaml
    key_path = CFG / "personnel_key.yml"
    if key_path.exists():
        try:
            key_data = _yaml.safe_load(key_path.read_text()) or {}
        except Exception:
            key_data = {}
        names = [e.get("name", "") for e in (key_data.get("entries") or {}).values() if e.get("name")]
        kp_dir = _DATA / "key_personnel"
        if kp_dir.exists():
            for f in kp_dir.glob("*.yml"):
                text = f.read_text()
                for n in names:
                    if n and n in text:
                        real_name_violations += 1
                        findings.append({
                            "tier": "critical",
                            "issue": f"Real name '{n}' present in data/key_personnel/{f.name} — must be pseudonymized to cstaff_NNN",
                            "fix": "Replace the name with the cstaff_NNN id; name is resolved at render time from config/personnel_key.yml (gitignored).",
                        })
        if real_name_violations > 0:
            no_real_name = max(0, 5 - real_name_violations)

    dim_scores = {
        "no_pii_in_docx": no_pii_docx,
        "no_pii_in_yamls": no_pii_yaml,
        "no_real_name_in_data": no_real_name,
    }
    weighted = compute_weighted_total(dim_scores, WEIGHTS)
    return JudgeResult(
        judge_id="pii_leak",
        dim_scores=dim_scores,
        weighted_total=weighted,
        verdict=band(weighted),
        findings=findings,
        notes=f"docx_pii={docx_pii_count} yaml_pii={yaml_pii_count} real_name_violations={real_name_violations}",
    )
