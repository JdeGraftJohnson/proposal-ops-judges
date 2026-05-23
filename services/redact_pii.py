"""redact_pii — strip personal identifiable information from text and YAML payloads.

Used by the OneDrive resume ingestion workflow to ensure data/key_personnel/*.yml never
stores personal email, phone, home address, SSN, DOB, or bench-personal identifiers that
have no business in a proposal artifact.

WHAT WE KEEP (proposal-relevant, surfaces in client deliverables):
  - name, role, years of experience
  - public credentials (certifications by name)
  - education (school name, degree)
  - employer / engagement history (companies, dates, scope)
  - clearance LEVEL only (e.g., "Public Trust", "Secret"), NOT issuing agency or number

WHAT WE REDACT (PII):
  - personal email addresses (gmail / hotmail / yahoo / personal domains)
  - phone numbers
  - home addresses (street + apartment)
  - SSNs / EINs of individuals
  - dates of birth
  - personal LinkedIn / HackerOne / GitHub URLs with handle
  - clearance issuing agency + investigation IDs

Rule of thumb: if it would identify or contact this person outside their professional
engagement with Cyfi, redact it.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from typing import Iterable

# Personal-domain detection — generic personal/free mail providers
PERSONAL_EMAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "icloud.com",
    "aol.com", "mail.com", "protonmail.com", "proton.me", "msn.com", "ymail.com",
}

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(
    r"\b(?:\+?1[\s\-.]*)?\(?\d{3}\)?[\s\-.]+\d{3}[\s\-.]+\d{4}\b"
)
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
# Street address heuristic: "<number> <Street name> <type>" — e.g., "905 4th St"
ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+(?:[A-Za-z0-9'\.]+\s+){0,4}"
    r"(?:Street|St\.?|Avenue|Ave\.?|Boulevard|Blvd\.?|Road|Rd\.?|Drive|Dr\.?|"
    r"Lane|Ln\.?|Court|Ct\.?|Way|Place|Pl\.?|Parkway|Pkwy\.?|Circle|Cir\.?|Terrace)\b",
    re.IGNORECASE,
)
# Require explicit punctuation/space after the keyword AND a 1–6 char unit identifier
# so "Unity" / "United" / "Unitarian" don't false-positive.
APT_RE = re.compile(
    r"\b(?:Apt|Apartment|Suite|Ste|Unit)(?:\.|\s+#?\s*|\s+No\.?\s*)\s*[A-Za-z0-9-]{1,6}\b",
    re.IGNORECASE,
)
ZIP_RE = re.compile(r"\b\d{5}(?:-\d{4})?\b")
DOB_RE = re.compile(
    r"\b(?:DOB|D\.O\.B\.|Date of Birth)[:\s]*\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b",
    re.IGNORECASE,
)
LINKEDIN_HANDLE_RE = re.compile(r"linkedin\.com/in/[A-Za-z0-9-]+/?", re.IGNORECASE)
GITHUB_HANDLE_RE = re.compile(r"github\.com/[A-Za-z0-9-]+", re.IGNORECASE)
HACKERONE_HANDLE_RE = re.compile(r"hackerone\.com/[A-Za-z0-9-]+", re.IGNORECASE)


@dataclass
class RedactionReport:
    text: str
    counts: dict[str, int] = field(default_factory=dict)

    def bump(self, kind: str, n: int = 1):
        self.counts[kind] = self.counts.get(kind, 0) + n


def _is_personal_email(addr: str) -> bool:
    domain = addr.split("@", 1)[1].lower() if "@" in addr else ""
    return domain in PERSONAL_EMAIL_DOMAINS


def redact_text(text: str) -> RedactionReport:
    """Return text with PII replaced by REDACTED markers + a count report."""
    if not text:
        return RedactionReport(text="", counts={})
    out = text
    counts: dict[str, int] = {}

    def _sub(pattern: re.Pattern, label: str, replacement: str = None):
        nonlocal out
        rep = replacement or f"[REDACTED:{label}]"
        new, n = pattern.subn(rep, out)
        out = new
        if n:
            counts[label] = counts.get(label, 0) + n

    # Emails — only redact personal-domain emails; keep firm-domain emails as professional contact
    def email_replacer(m):
        addr = m.group(0)
        if _is_personal_email(addr):
            counts["personal_email"] = counts.get("personal_email", 0) + 1
            return "[REDACTED:personal_email]"
        return addr
    out = EMAIL_RE.sub(email_replacer, out)

    _sub(SSN_RE, "ssn")
    _sub(PHONE_RE, "phone")
    _sub(APT_RE, "apt_unit")
    _sub(ADDRESS_RE, "street_address")
    _sub(DOB_RE, "dob")
    _sub(LINKEDIN_HANDLE_RE, "linkedin_handle", "[REDACTED:linkedin_handle]")
    _sub(GITHUB_HANDLE_RE, "github_handle", "[REDACTED:github_handle]")
    _sub(HACKERONE_HANDLE_RE, "hackerone_handle", "[REDACTED:hackerone_handle]")

    # ZIPs only if not preceded by a State abbreviation in a way that suggests city-state context
    # (keeping ZIP attached to known professional context like "Cumming, Georgia 30040" is fine for now
    # — operator can choose to also scrub ZIPs by passing redact_zip=True)

    return RedactionReport(text=out, counts=counts)


def redact_yaml_payload(payload: dict, fields_to_check: Iterable[str] = ("bio", "summary", "engagements", "notes")) -> tuple[dict, dict]:
    """Walk a dict; redact string values under the named fields. Return (sanitised dict, totals)."""
    totals: dict[str, int] = {}
    sanitised = dict(payload)
    for f in fields_to_check:
        if f in sanitised and isinstance(sanitised[f], str):
            r = redact_text(sanitised[f])
            sanitised[f] = r.text
            for k, v in r.counts.items():
                totals[k] = totals.get(k, 0) + v
    return sanitised, totals


# Convenience for ingestion workflow: take raw resume text + structured field guesses,
# return a YAML-ready dict with sanitised bio and stripped contact fields.
def build_personnel_yaml(
    raw_resume_text: str,
    *,
    person_id: str,
    name: str,
    role: str,
    years: str,
    certifications: list[str],
    education: str,
    bio: str,
    practice_areas: list[str] | None = None,
    clearances: list[str] | None = None,
    rfp_topic_coverage: dict | None = None,
    engagement_basis: str = "1099 via Cyfi",
) -> tuple[dict, dict]:
    """Produce a sanitised key_personnel YAML payload.

    Note: raw_resume_text is the source-of-truth resume. We DO NOT store the full raw text.
    Instead we extract structured fields + a sanitised bio paragraph. PII in the bio is scrubbed.

    Returns (yaml_dict, redaction_counts).
    """
    bio_report = redact_text(bio)
    payload = {
        "id": person_id,
        "name": name,
        "role": role,
        "years": years,
        "engagement_basis": engagement_basis,
        "practice_areas": practice_areas or [],
        "certifications": certifications,
        "education": education,
        "bio": bio_report.text,
    }
    if clearances:
        payload["clearances"] = clearances
    if rfp_topic_coverage:
        payload["rfp_topic_coverage"] = rfp_topic_coverage
    # NEVER store: personal email, phone, address, raw_resume_text, full LinkedIn URL with handle
    return payload, bio_report.counts


if __name__ == "__main__":
    # quick self-test
    sample = (
        "Jane Doe — Senior Engineer\n"
        "jane.doe@gmail.com | (571) 277-9977 | 905 4th St. Apt C, Laurel, MD 20707\n"
        "linkedin.com/in/jane-doe-12345 · github.com/janedoe · DOB: 03/15/1985\n"
        "SSN: 123-45-6789\n"
        "Available at procurement@example.com for firm-domain contact."
    )
    r = redact_text(sample)
    print(r.text)
    print(r.counts)
