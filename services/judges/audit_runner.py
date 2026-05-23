"""audit_runner.py — Python (non-LLM) half of the synergistic judge audit pipeline.

Two-phase CLI:
  --plan   Reads scorecard.json, decides which auditors to invoke, writes audit_plan.json.
           Fast, free, instant. Run before the judge-orchestrator agent.

  --merge  Reads AUDIT.md (written by judge-orchestrator), parses auditor verdicts,
           produces COMPOSITE_SCORECARD.md. Run after the agent completes.

Synergy contract:
  run_all.py → scorecard.json
  audit_runner --plan → audit_plan.json        (Python: what to audit)
  judge-orchestrator agent → AUDIT.md          (LLM: qualitative verification)
  audit_runner --merge → COMPOSITE_SCORECARD.md (Python: merge + final verdict)

The Python track handles: gating (PII, thresholds), audit planning (which judges have
findings worth auditing), and post-audit score merging. The LLM track handles: per-finding
confirmation/dismissal and semantic gap detection.
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "out"

# Auditor registry: judge_id → agent name (matches ~/.claude/agents/<name>.md)
AUDITOR_MAP: dict[str, str] = {
    "styling":              "styling-auditor",
    "formatting_alignment": "formatting-alignment-auditor",
    "section_length":       "section-length-auditor",
    "past_perf_coverage":   "past-perf-auditor",
    "named_personnel":      "named-personnel-auditor",
    "compliance_coverage":  "compliance-reviewer",   # reuses existing compliance agent
}

# Skip audit when a judge has no findings at all and scored perfectly.
_SKIP_IF_SCORE_GTE = 5.0
# Always audit if findings count exceeds this threshold.
_ALWAYS_AUDIT_IF_FINDINGS_GTE = 1


def _judges_dir(rfp_id: str) -> Path:
    d = OUT / rfp_id / "judges"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load_scorecard(rfp_id: str) -> dict:
    p = _judges_dir(rfp_id) / "scorecard.json"
    if not p.exists():
        sys.exit(f"scorecard.json not found at {p}. Run: python -m services.judges.run_all --rfp {rfp_id} first.")
    return json.loads(p.read_text())


# ── PLAN ──────────────────────────────────────────────────────────────────────

def plan(rfp_id: str) -> dict:
    """Decide which auditors to invoke based on scorecard findings and scores."""
    sc = _load_scorecard(rfp_id)

    # PII gate — mirrors review-all.md Phase 1
    for r in sc.get("judges", []):
        if r.get("judge_id") == "pii_leak" and r.get("weighted_total", 5) < 5.0:
            sys.exit(
                "[audit_runner] PII leak detected — audit blocked. "
                "Fix data layer before running audit."
            )

    to_run: list[dict] = []
    skipped: list[dict] = []

    for r in sc.get("judges", []):
        judge_id = r.get("judge_id", "")
        auditor = AUDITOR_MAP.get(judge_id)
        if not auditor:
            continue  # no auditor registered for this judge

        verdict = r.get("verdict", "")
        score = r.get("weighted_total", 0.0)
        findings = r.get("findings", []) or []
        n_findings = len(findings)

        # Skip judges that are clean and have no findings
        if score >= _SKIP_IF_SCORE_GTE and n_findings == 0:
            skipped.append({
                "auditor": auditor,
                "judge_id": judge_id,
                "reason": f"score={score:.2f}, no findings — clean pass",
            })
            continue

        # Skip error/not_implemented judges — nothing to audit
        if verdict in ("error", "not_implemented"):
            skipped.append({
                "auditor": auditor,
                "judge_id": judge_id,
                "reason": f"verdict={verdict} — deterministic judge failed; fix before auditing",
            })
            continue

        to_run.append({
            "auditor": auditor,
            "judge_id": judge_id,
            "score": score,
            "findings_count": n_findings,
            "reason": f"score={score:.2f}, {n_findings} finding(s)",
        })

    # Group auditors that can run in parallel (no inter-dependency):
    # Round 1: visual/format auditors (read DOCX, no shared state)
    # Round 2: content/personnel auditors (may reference round 1 findings)
    round1 = {"styling-auditor", "formatting-alignment-auditor", "section-length-auditor"}
    round2 = {"past-perf-auditor", "named-personnel-auditor", "compliance-reviewer"}

    g1 = [a["auditor"] for a in to_run if a["auditor"] in round1]
    g2 = [a["auditor"] for a in to_run if a["auditor"] in round2]
    parallel_groups = [g for g in [g1, g2] if g]

    audit_plan = {
        "rfp_id": rfp_id,
        "planned_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "pre_audit_composite": sc.get("composite_weighted_total", 0.0),
        "auditors_to_run": to_run,
        "skip": skipped,
        "parallel_groups": parallel_groups,
    }

    out_path = _judges_dir(rfp_id) / "audit_plan.json"
    out_path.write_text(json.dumps(audit_plan, indent=2))

    # Human-readable summary
    print(f"[audit_runner] Plan for {rfp_id}")
    print(f"  Pre-audit composite: {sc.get('composite_weighted_total', 0):.2f} / 5")
    print(f"  Auditors to run ({len(to_run)}): {', '.join(a['auditor'] for a in to_run)}")
    if skipped:
        print(f"  Skipped ({len(skipped)}): {', '.join(s['auditor'] for s in skipped)}")
    print(f"  Parallel groups: {parallel_groups}")
    print(f"  Wrote: {out_path}")
    print()
    print("Next step: invoke judge-orchestrator agent with rfp_id =", rfp_id)
    return audit_plan


# ── MERGE ─────────────────────────────────────────────────────────────────────

def _parse_adjusted_scores(audit_md: str) -> dict[str, float]:
    """Extract per-judge adjusted scores from AUDIT.md."""
    scores: dict[str, float] = {}
    # Pattern: lines like "- Post-audit score: X.XX" under "### <judge_id>"
    current_judge = None
    for line in audit_md.splitlines():
        m = re.match(r"^###\s+(\w+)", line)
        if m:
            current_judge = m.group(1)
        if current_judge:
            m2 = re.match(r".*[Pp]ost.audit score[:\s]+([0-9.]+)", line)
            if m2:
                try:
                    scores[current_judge] = float(m2.group(1))
                except ValueError:
                    pass
    # Also look for <adjusted_score> XML tags anywhere in the file
    for m in re.finditer(r"<adjusted_score>([0-9.]+)</adjusted_score>", audit_md):
        # These are per-auditor; we need context to map them — skip if judge already found
        pass
    return scores


def _parse_new_findings(audit_md: str) -> list[dict]:
    """Extract new findings from the AUDIT.md ## All New Findings section."""
    findings: list[dict] = []
    in_section = False
    for line in audit_md.splitlines():
        if "## All New Findings" in line:
            in_section = True
            continue
        if in_section and line.startswith("## "):
            break
        if in_section and line.strip():
            # Expected format: "- critical: issue text — fix text"
            m = re.match(r"[-*]\s*(critical|important|suggestion)[:\s]+(.+?)(?:\s+—\s+(.+))?$", line, re.I)
            if m:
                findings.append({
                    "tier": m.group(1).lower(),
                    "issue": m.group(2).strip(),
                    "fix": m.group(3).strip() if m.group(3) else "",
                    "source": "audit",
                })
    return findings


def merge(rfp_id: str) -> dict:
    """Read AUDIT.md, merge adjusted scores and new findings, write COMPOSITE_SCORECARD.md."""
    audit_md_path = _judges_dir(rfp_id) / "AUDIT.md"
    if not audit_md_path.exists():
        sys.exit(
            f"AUDIT.md not found at {audit_md_path}. "
            "Run the judge-orchestrator agent first."
        )

    audit_md = audit_md_path.read_text()
    sc = _load_scorecard(rfp_id)

    adjusted_scores = _parse_adjusted_scores(audit_md)
    new_findings = _parse_new_findings(audit_md)

    # Build composite from post-audit scores (fall back to pre-audit if not in AUDIT.md)
    post_scores: list[float] = []
    judge_rows: list[str] = []

    for r in sc.get("judges", []):
        jid = r["judge_id"]
        pre = r.get("weighted_total", 0.0)
        post = adjusted_scores.get(jid, pre)
        verdict = r.get("verdict", "—")
        if verdict in ("error", "not_implemented"):
            judge_rows.append(f"| `{jid}` | {pre:.2f} | — | {post:.2f} | {verdict} |")
        else:
            post_scores.append(post)
            delta = f"+{post-pre:.2f}" if post > pre else f"{post-pre:.2f}"
            judge_rows.append(f"| `{jid}` | {pre:.2f} | {delta} | {post:.2f} | {verdict} |")

    post_composite = round(min(post_scores, default=0.0), 2)
    pre_composite = sc.get("composite_weighted_total", 0.0)

    # Verdict band
    bands = [(4.2, "Submit as-is"), (3.5, "Strong; tighten"), (2.5, "Needs rework"), (0.0, "Do not submit")]
    composite_verdict = next(label for thresh, label in bands if post_composite >= thresh)

    # Write composite markdown
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    lines = [
        f"# Composite Scorecard — {rfp_id}",
        f"Merged: {now}",
        f"Pre-audit composite: **{pre_composite:.2f} / 5**",
        f"Post-audit composite: **{post_composite:.2f} / 5**  ({composite_verdict})",
        "",
        "| Judge | Pre-audit | Δ | Post-audit | Verdict |",
        "|---|---|---|---|---|",
        *judge_rows,
        "",
    ]

    if new_findings:
        lines += [
            f"## New Findings from Audit ({len(new_findings)})",
            "",
        ]
        for f in new_findings:
            lines.append(f"- **{f['tier'].upper()}**: {f['issue']}")
            if f.get("fix"):
                lines.append(f"  Fix: {f['fix']}")
        lines.append("")

    composite_md = "\n".join(lines)
    out_path = _judges_dir(rfp_id) / "COMPOSITE_SCORECARD.md"
    out_path.write_text(composite_md)

    result = {
        "rfp_id": rfp_id,
        "pre_audit_composite": pre_composite,
        "post_audit_composite": post_composite,
        "composite_verdict": composite_verdict,
        "new_findings_count": len(new_findings),
        "adjusted_judges": list(adjusted_scores.keys()),
    }

    print(composite_md)
    print(f"Wrote: {out_path}")
    return result


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description="Python half of the judge audit pipeline.")
    ap.add_argument("--rfp", required=True)
    ap.add_argument("--plan", action="store_true", help="Generate audit_plan.json from scorecard.json")
    ap.add_argument("--merge", action="store_true", help="Merge AUDIT.md into COMPOSITE_SCORECARD.md")
    args = ap.parse_args()

    if args.plan and args.merge:
        ap.error("Use --plan OR --merge, not both.")
    if not args.plan and not args.merge:
        ap.error("Specify --plan or --merge.")

    if args.plan:
        plan(args.rfp)
    elif args.merge:
        merge(args.rfp)


if __name__ == "__main__":
    main()
