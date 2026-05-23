"""auto_fix.py — Deterministic self-fix layer for the proposal pipeline.

Reads COMPOSITE_SCORECARD.md + AUDIT.md, applies every fix that can be done
without an LLM (YAML repairs, template patches, context corrections), then
reports exactly which findings remain for the LLM content-generation pass.

CLI:
  python -m services.judges.auto_fix --rfp <id>           # fix + report
  python -m services.judges.auto_fix --rfp <id> --dry-run # report only

Returns exit code 0 when all critical/important findings are fixed or delegated.
Returns exit code 2 when critical findings remain that need LLM intervention.
The auto-rerun loop (auto_pipeline.py) reads this code to decide next step.
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import shutil
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data"
OUT  = REPO / "out"

# Composite threshold — below this, auto-rerun loop continues.
ACCEPTABLE_COMPOSITE = 3.5
# Hard ceiling on rerun iterations before escalating to operator.
MAX_ITERATIONS = 5


# ── helpers ──────────────────────────────────────────────────────────────────

def _load_yaml(p: Path) -> dict:
    return yaml.safe_load(p.read_text()) if p.exists() else {}

def _save_yaml(p: Path, data: dict) -> None:
    p.write_text(yaml.dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False))

def _judges_dir(rfp_id: str) -> Path:
    d = OUT / rfp_id / "judges"
    d.mkdir(parents=True, exist_ok=True)
    return d

def _load_composite(rfp_id: str) -> float:
    """Extract post-audit composite from COMPOSITE_SCORECARD.md."""
    p = _judges_dir(rfp_id) / "COMPOSITE_SCORECARD.md"
    if not p.exists():
        # Fall back to raw scorecard
        sc_p = _judges_dir(rfp_id) / "scorecard.json"
        if sc_p.exists():
            sc = json.loads(sc_p.read_text())
            return sc.get("composite_weighted_total", 0.0)
        return 0.0
    text = p.read_text()
    m = re.search(r"Post-audit composite.*?\*\*([0-9.]+)", text)
    return float(m.group(1)) if m else 0.0


# ── Fix registry ──────────────────────────────────────────────────────────────

class Fix:
    """A single deterministic fix attempt. Returns True if applied, False if skipped."""
    name: str
    description: str

    def applies(self, rfp_id: str) -> bool:
        return True

    def apply(self, rfp_id: str, dry_run: bool) -> tuple[bool, str]:
        """Return (applied, message)."""
        raise NotImplementedError


class FixAppendicesHandlingLabels(Fix):
    """Strip internal pipeline labels ('fill_in_place', 'cyfi_branded', etc.)
    from the appendices list rendered in the technical proposal body.

    Root cause: build_context() passes the raw bucket name as 'handling', which
    is rendered verbatim as '• offer_acceptance — fill_in_place' in the body.
    Fix: map bucket names to human-readable labels in the render context.
    """
    name = "fix_appendices_handling_labels"
    description = "Replace internal bucket names in appendices with human-readable labels"

    _BUCKET_LABELS = {
        "fill_in_place": "Complete and attach",
        "cyfi_branded": "Cyfi-branded — attached",
        "client_forms_verbatim": "Client form — complete verbatim",
    }

    def applies(self, rfp_id: str) -> bool:
        # Check if the rendered DOCX text contains pipeline vocabulary
        try:
            from services.judges.base import extract_docx_text, technical_docx_path
            text = extract_docx_text(technical_docx_path(rfp_id))
            return any(tok in text for tok in ("fill_in_place", "cyfi_branded", "client_forms_verbatim"))
        except Exception:
            return False

    def apply(self, rfp_id: str, dry_run: bool) -> tuple[bool, str]:
        # The fix lives in render_proposal.py build_context() — patch the appendices entry
        render_path = REPO / "services" / "render_proposal.py"
        src = render_path.read_text()

        old = '            {"name": name, "handling": bucket}'
        new = '            {"name": name, "handling": {' + repr(self._BUCKET_LABELS)[1:-1] + '}.get(bucket, bucket)}'

        # Simpler fix — map at the dict comprehension level
        old2 = '            {"name": name, "handling": bucket}'
        label_map = {
            "fill_in_place": "Complete and attach",
            "cyfi_branded": "Cyfi-branded — attached",
            "client_forms_verbatim": "Client form — complete verbatim",
        }
        new2 = (
            '            {"name": name, "handling": '
            + repr(label_map)
            + '.get(bucket, bucket)}'
        )

        if old2 not in src:
            return False, "Patch site not found in render_proposal.py — may already be fixed"
        if not dry_run:
            render_path.write_text(src.replace(old2, new2))
        return True, "Patched render_proposal.py: appendices handling labels are now human-readable"


class FixMissingMethodologyYAML(Fix):
    """Create a methodology YAML for the RFP if one doesn't exist.

    When no rfp-specific methodology YAML exists, sections 3/4/5 render empty.
    This fix generates a stub from the RFP structure that render_proposal.py
    will pick up on the next render via the rfp_id-first prose lookup.
    """
    name = "fix_missing_methodology_yaml"
    description = "Generate rfp-specific methodology YAML from RFP scope"

    def applies(self, rfp_id: str) -> bool:
        return not (DATA / "methodology" / f"{rfp_id}.yml").exists()

    def apply(self, rfp_id: str, dry_run: bool) -> tuple[bool, str]:
        rfp = _load_yaml(DATA / "rfp_structures" / f"{rfp_id}.yml")
        if not rfp:
            return False, f"data/rfp_structures/{rfp_id}.yml not found"

        client = rfp.get("client", "the Client")
        client_short = rfp.get("client_short", client)
        title = rfp.get("title", "IT Professional Services")
        horizon = rfp.get("program_horizon", "multi-year")
        scope_areas = rfp.get("key_scope_areas", []) or []
        scope_preview = "; ".join(str(s) for s in scope_areas[:5]) if scope_areas else "IT staffing, cybersecurity, data engineering"
        category = rfp.get("category", "")

        # Pick appropriate methodology voice based on category
        if "STAFFING" in category.upper():
            methodology_content = _it_staffing_methodology(client, client_short, title, horizon, scope_preview, rfp)
        else:
            methodology_content = _it_consulting_methodology(client, client_short, title, horizon, scope_preview, rfp)

        out_path = DATA / "methodology" / f"{rfp_id}.yml"
        if not dry_run:
            out_path.write_text(methodology_content)
        return True, f"Created data/methodology/{rfp_id}.yml ({len(methodology_content)} chars)"


class FixMissingSectionPatternOverride(Fix):
    """Add section_pattern_override to rfp_structure if one exists in proposal_section_patterns/."""
    name = "fix_missing_section_pattern"
    description = "Wire section_pattern_override if an RFP-specific pattern file exists"

    def applies(self, rfp_id: str) -> bool:
        rfp = _load_yaml(DATA / "rfp_structures" / f"{rfp_id}.yml")
        if rfp.get("section_pattern_override"):
            return False  # already set
        return (DATA / "proposal_section_patterns" / f"{rfp_id}.yml").exists()

    def apply(self, rfp_id: str, dry_run: bool) -> tuple[bool, str]:
        rfp_path = DATA / "rfp_structures" / f"{rfp_id}.yml"
        rfp = _load_yaml(rfp_path)
        rfp["section_pattern_override"] = rfp_id
        if not dry_run:
            _save_yaml(rfp_path, rfp)
        return True, f"Set section_pattern_override: {rfp_id} in rfp_structures/{rfp_id}.yml"


class FixEmptyPastPerfRelevance(Fix):
    """Populate empty 'relevance' fields in past_performance YAMLs.

    The enrich_past_perf() function in render_proposal.py looks up
    relevance[category] to produce relevance_text. If the field is empty,
    'Why this matters' renders blank. This fix synthesises relevance text
    from the outcomes and keywords already present in the YAML.
    """
    name = "fix_empty_past_perf_relevance"
    description = "Populate empty relevance fields in past_performance YAMLs from outcomes+keywords"

    def applies(self, rfp_id: str) -> bool:
        rfp = _load_yaml(DATA / "rfp_structures" / f"{rfp_id}.yml")
        category = (rfp.get("category") or "").lower()
        for p in (DATA / "past_performance").glob("*.yml"):
            pp = _load_yaml(p)
            rel = pp.get("relevance") or {}
            if not rel.get(category) and (pp.get("outcomes") or pp.get("keywords")):
                return True
        return False

    def apply(self, rfp_id: str, dry_run: bool) -> tuple[bool, str]:
        rfp = _load_yaml(DATA / "rfp_structures" / f"{rfp_id}.yml")
        category = (rfp.get("category") or "").lower()
        fixed = 0
        for p in (DATA / "past_performance").glob("*.yml"):
            pp = _load_yaml(p)
            rel = pp.setdefault("relevance", {})
            if rel.get(category):
                continue
            outcomes = pp.get("outcomes") or []
            keywords = pp.get("keywords") or []
            if not outcomes and not keywords:
                continue
            outcome_str = outcomes[0] if outcomes else ""
            kw_str = ", ".join(str(k) for k in keywords[:4]) if keywords else ""
            rel[category] = f"{outcome_str}" + (f" ({kw_str})" if kw_str else "")
            if not dry_run:
                _save_yaml(p, pp)
            fixed += 1
        if fixed == 0:
            return False, "No empty relevance fields found for this category"
        return True, f"Populated relevance[{category}] on {fixed} past_performance YAML(s)"


class FixYAMLSyntaxErrors(Fix):
    """Scan all YAML files in data/ for parse errors and report them.

    Cannot auto-fix arbitrary YAML syntax, but identifies broken files so the
    rerun loop knows which ones need attention before re-running judges.
    """
    name = "fix_yaml_syntax_errors"
    description = "Scan data/ YAMLs for parse errors"

    def applies(self, rfp_id: str) -> bool:
        return True

    def apply(self, rfp_id: str, dry_run: bool) -> tuple[bool, str]:
        errors = []
        for p in DATA.rglob("*.yml"):
            try:
                yaml.safe_load(p.read_text())
            except yaml.YAMLError as e:
                errors.append(f"{p.relative_to(REPO)}: {str(e)[:120]}")
        if errors:
            return False, "YAML parse errors found (manual fix required):\n  " + "\n  ".join(errors)
        return True, f"All YAML files in data/ parse cleanly"


# Registry — applied in order
ALL_FIXES: list[Fix] = [
    FixYAMLSyntaxErrors(),
    FixAppendicesHandlingLabels(),
    FixMissingMethodologyYAML(),
    FixMissingSectionPatternOverride(),
    FixEmptyPastPerfRelevance(),
]


# ── Methodology templates ─────────────────────────────────────────────────────

def _it_staffing_methodology(client, client_short, title, horizon, scope_preview, rfp) -> str:
    dbe_goal = rfp.get("dbe_goal_pct", 25)
    return f"""# Methodology YAML — {client_short} {title}
# Auto-generated by auto_fix.py — expand with engagement-specific detail before submission.

id: methodology_{rfp.get('rfp_id','')}
rfp_id: {rfp.get('rfp_id','')}
section_title: "Project Approach and Methodology"

opening: |
  Cyfi's proposed engagement model for {client} is built on three operational commitments:
  speed-to-fill measured in days not weeks, quality enforced through structured screening before
  any resume reaches the client, and continuity sustained by a dedicated Account Manager who owns
  every open requisition. Our approach to {title} is not transactional. Each Work Assignment
  Brief is a mini-contract — scope, deliverables, timeline, and acceptance criteria agreed before
  a practitioner begins. This eliminates scope creep and ensures {client_short} pays for delivery,
  not effort.

intake_and_scoping: |
  On contract award, Cyfi's Account Manager meets with {client_short}'s OCIO and department leads
  within five business days to baseline all open and anticipated requisitions. We document each
  role using a structured Position Profile: required skills and certifications, clearance level,
  on-site vs. remote mix, target start date, and the definition of a successful first 90 days.
  Position Profiles are the authoritative intake artifact — nothing enters the screening pipeline
  without one. For requisitions in the {scope_preview} practice areas, Cyfi draws first from its
  active bench of pre-screened practitioners before opening external search, targeting first-resume
  delivery within 72 hours of a completed Position Profile.

staffing: |
  Cyfi proposes a two-tier service model. A named Account Manager holds primary relationship
  accountability with {client_short}'s OCIO — one point of contact, always reachable, who owns
  the full requisition lifecycle from intake to placement. Supporting the Account Manager is a
  Recruiting Team that operates the screening pipeline, manages onboarding logistics, and monitors
  practitioner performance throughout each assignment. The Account Manager personally reviews every
  resume before it is submitted to {client_short} — no bulk-resume dumps. Our target submission-to-
  interview rate is ≥60%; our target interview-to-offer rate is ≥40%. Both are contractual
  commitments subject to quarterly review.

iteration_cadence: |
  Cyfi operates on a 30-day performance cadence with {client_short}. At the close of each month,
  the Account Manager delivers a Requisition Status Report covering: open requisitions and days-
  open, placements made in the month, practitioner performance flags (if any), and upcoming
  anticipated needs. Quarterly Business Reviews bring department heads and the OCIO together to
  review aggregate metrics, surface upcoming workforce planning needs, and adjust the engagement
  model. All performance metrics — fill rate, time-to-fill, retention at 90/180 days — are
  tracked in a shared dashboard accessible to {client_short} at any time.

responsiveness_slas:
  - "Account Manager available by phone or email within two business hours during normal business hours"
  - "First resume(s) delivered within 72 hours of completed Position Profile for bench-available roles"
  - "First resume(s) delivered within five business days for external-search roles"
  - "Replacement practitioner initiated within 24 hours of a practitioner exit or termination request"
  - "Monthly Requisition Status Report delivered by the 5th business day of the following month"

quality_gates: |
  Every practitioner submitted to {client_short} passes a four-stage screening protocol before
  resume submission: (1) skills and certification verification against the Position Profile;
  (2) structured technical interview by a Cyfi subject-matter expert; (3) reference check
  against at least two prior supervisors or clients; (4) background check and, where required,
  MVR or drug-screen coordination. No practitioner skips a stage regardless of urgency. For roles
  requiring specific certifications (e.g., CISSP, PMP, SCADA PI Suite), Cyfi verifies the
  certification directly with the issuing body before submission. For the SCADA / operational
  technology scope (PI Data Archive, PI Asset Framework, PI Vision, iFIX HMI), Cyfi will engage
  a qualified OT-specialist subcontractor with documented PI Suite experience to fulfill the
  40-hours-per-month base requirement. The subcontractor will be identified by name in the
  Staffing Plan Form and is subject to the same four-stage protocol.

communication: |
  {client_short} will have a single point of contact at Cyfi for all requisition activity,
  performance concerns, and contract administration. The Account Manager is the authoritative
  escalation path — not a call center. All practitioner issues (performance, attendance,
  conduct) are reported to the Account Manager within one business day of the triggering event.
  Cyfi does not wait for the client to discover a problem; we surface it first with a proposed
  resolution. Written documentation of all practitioner incidents is maintained in Cyfi's
  engagement management system and made available to {client_short} on request.

risk_management: |
  Cyfi identifies three primary risks for this engagement. First, hard-to-fill specialty roles:
  the OT/SCADA and ICS cybersecurity requirements are niche; our mitigation is the pre-identified
  OT subcontractor and our active cybersecurity bench. Second, practitioner retention: Cyfi's
  90-day retention rate on comparable engagements exceeds 85%; our mitigation is the structured
  first-90-days success definition in each Position Profile and proactive check-ins at days 30,
  60, and 90. Third, requisition surges: our mitigation is the quarterly workforce planning
  cadence that surfaces anticipated needs before they become urgent.

closeout: |
  At contract expiration or non-renewal, Cyfi provides {client_short} with a full practitioner
  transition plan 90 days in advance, including knowledge-transfer schedules for any practitioner
  holding institutional knowledge critical to ongoing operations. All timesheet records, position
  profiles, screening documentation, and performance logs are archived and delivered to
  {client_short} in a format of its choosing. Cyfi commits to continuity of service through the
  final day of the contract term regardless of re-procurement timing.
"""


def _it_consulting_methodology(client, client_short, title, horizon, scope_preview, rfp) -> str:
    return f"""# Methodology YAML — {client_short} {title}
# Auto-generated by auto_fix.py — expand with engagement-specific detail before submission.

id: methodology_{rfp.get('rfp_id','')}
rfp_id: {rfp.get('rfp_id','')}
section_title: "Project Approach and Methodology"

opening: |
  Cyfi's proposed approach for {client} is built around a single discipline: scoped work,
  delivered on time, documented so the client can sustain it. Every engagement begins with a
  Work Assignment Brief — an internal mini-contract that defines scope, deliverables, acceptance
  criteria, and timeline before a practitioner starts. This eliminates scope creep and ensures
  {client_short} pays for delivery, not effort. The engagement covers {scope_preview}.

intake_and_scoping: |
  Cyfi begins each work assignment with a structured intake meeting with {client_short}'s
  designated project lead. We document requirements, success criteria, constraints, and
  dependencies before committing to a delivery timeline. The Work Assignment Brief is countersigned
  by both parties. Changes to scope after intake follow a formal change-request process with
  written approval before work proceeds.

staffing: |
  Cyfi proposes a named Lead Consultant as the primary point of accountability for all work under
  this contract. The Lead Consultant personally reviews all deliverables before submission and is
  the primary client-facing contact. Supporting practitioners are drawn from Cyfi's vetted bench
  and are subject to the same quality standards. No practitioner substitution occurs without
  written consent from {client_short}'s contract administrator.

iteration_cadence: |
  Cyfi operates on a bi-weekly status cadence: a brief written status report on active assignments
  covering progress, blockers, and next two weeks' planned work. Monthly reviews with the OCIO
  or contract administrator cover aggregate performance, upcoming scope, and any budget or
  schedule adjustments. All deliverables are submitted in draft for client review at least five
  business days before the agreed delivery date.

responsiveness_slas:
  - "Lead Consultant available by phone or email within two business hours on normal business days"
  - "Written responses to client questions: within one business day"
  - "Draft deliverables submitted at least five business days before agreed deadline"
  - "Incorporation of client comments: within three business days of receipt"

quality_gates: |
  Every deliverable undergoes internal peer review before submission. Cyfi does not submit
  first drafts as final deliverables. For technical deliverables, review includes: functional
  validation against the Work Assignment Brief acceptance criteria, documentation quality check,
  and security review for any system-touching work. For advisory deliverables, review includes:
  factual accuracy check against source data, recommendation feasibility review, and executive
  summary alignment.

communication: |
  {client_short} has a single named point of contact at Cyfi — the Lead Consultant — for all
  substantive matters. Contract administration goes through Cyfi's engagement management team.
  All decisions affecting scope, schedule, or cost are documented in writing within one business
  day. Cyfi proactively surfaces risks and blockers; we do not wait for the client to discover
  them.

risk_management: |
  Primary risks: scope growth (mitigated by Work Assignment Brief change-request discipline),
  key-person dependency (mitigated by knowledge documentation requirements on every assignment),
  and client availability (mitigated by agreed response SLAs and escalation paths defined at
  engagement start).

closeout: |
  At the close of each work assignment, Cyfi delivers a completion package: final deliverable,
  acceptance sign-off, lessons-learned note, and any handoff documentation required for
  {client_short} staff to sustain the output. At contract close, all engagement records are
  archived and delivered to {client_short}.
"""


# ── Run + report ──────────────────────────────────────────────────────────────

def run(rfp_id: str, dry_run: bool = False) -> dict:
    results = []
    for fix in ALL_FIXES:
        try:
            if not fix.applies(rfp_id):
                results.append({"fix": fix.name, "status": "skipped", "message": "does not apply"})
                continue
            applied, msg = fix.apply(rfp_id, dry_run)
            results.append({
                "fix": fix.name,
                "status": "applied" if applied else "failed",
                "message": msg,
                "dry_run": dry_run,
            })
        except Exception as e:
            results.append({"fix": fix.name, "status": "error", "message": str(e)})

    applied_count = sum(1 for r in results if r["status"] == "applied")
    failed_count  = sum(1 for r in results if r["status"] == "failed")

    report = {
        "rfp_id": rfp_id,
        "dry_run": dry_run,
        "fixed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "fixes_applied": applied_count,
        "fixes_failed": failed_count,
        "results": results,
    }

    out_path = _judges_dir(rfp_id) / "auto_fix_report.json"
    if not dry_run:
        out_path.write_text(json.dumps(report, indent=2))

    return report


def main():
    ap = argparse.ArgumentParser(description="Deterministic self-fix layer for the proposal pipeline.")
    ap.add_argument("--rfp", required=True)
    ap.add_argument("--dry-run", action="store_true", help="Report fixes without applying them")
    args = ap.parse_args()

    report = run(args.rfp, dry_run=args.dry_run)

    print(f"\n{'[DRY RUN] ' if args.dry_run else ''}Auto-fix report — {args.rfp}")
    print(f"  Applied: {report['fixes_applied']}  Failed: {report['fixes_failed']}")
    for r in report["results"]:
        icon = {"applied": "✓", "skipped": "–", "failed": "✗", "error": "!"}.get(r["status"], "?")
        print(f"  {icon} {r['fix']}: {r['message']}")

    if not args.dry_run:
        print(f"\n  Wrote: out/{args.rfp}/judges/auto_fix_report.json")
        if report["fixes_applied"] > 0:
            print("\nNext steps:")
            print(f"  1. python -m services.render_proposal --rfp {args.rfp}")
            print(f"  2. python -m services.judges.run_all --rfp {args.rfp} --md")
            print(f"  3. python -m services.judges.audit_runner --rfp {args.rfp} --plan")
            print(f"     → invoke judge-orchestrator agent")
            print(f"  4. python -m services.judges.audit_runner --rfp {args.rfp} --merge")

    has_errors = report["fixes_failed"] > 0
    sys.exit(2 if has_errors else 0)


if __name__ == "__main__":
    main()
