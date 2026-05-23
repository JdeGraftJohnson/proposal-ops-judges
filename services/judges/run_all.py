"""run_all — orchestrate the deterministic judges. CLI + library.

Usage:
    python -m services.judges.run_all --rfp seattle_26-008-S
    python -m services.judges.run_all --rfp tucson_260222 --md
    python -m services.judges.run_all --rfp <id> --silent
    python -m services.judges.run_all --emit-stop-summary       # for Stop hook
"""
from __future__ import annotations
import argparse
import datetime
import importlib
import json
import os
import sys
import time
from pathlib import Path

from .base import OUT, judges_dir, JudgeResult

# Registered judges — name → module path. Each module exposes score(rfp_id) -> JudgeResult.
JUDGES = [
    ("pii_leak", "services.judges.pii_leak"),
    ("unresolved_tokens", "services.judges.unresolved_tokens"),
    ("styling", "services.judges.styling"),
    ("formatting_alignment", "services.judges.formatting_alignment"),
    ("section_length", "services.judges.section_length"),
    ("compliance_coverage", "services.judges.compliance_coverage"),
    ("pricing_math", "services.judges.pricing_math"),
    ("past_perf_coverage", "services.judges.past_perf_coverage"),
    ("named_personnel", "services.judges.named_personnel"),
    # onedrive_topology_drift measures repo hygiene, not proposal quality (Bug 4).
    # Moved to scripts/repo_health.py to run separately.
]

# Repo-health judges — run separately via scripts/repo_health.py, not per-proposal.
REPO_HEALTH_JUDGES = [
    ("onedrive_topology_drift", "services.judges.onedrive_topology_drift"),
]


def _try_score(judge_id: str, module_path: str, rfp_id: str) -> dict:
    try:
        mod = importlib.import_module(module_path)
    except ModuleNotFoundError:
        return {
            "judge_id": judge_id,
            "dim_scores": {},
            "weighted_total": 0.0,
            "verdict": "not_implemented",
            "findings": [{"tier": "suggestion", "issue": f"{module_path} not yet implemented", "fix": ""}],
            "measured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
    try:
        result: JudgeResult = mod.score(rfp_id)
        return result.to_dict()
    except Exception as e:
        return {
            "judge_id": judge_id,
            "dim_scores": {},
            "weighted_total": 0.0,
            "verdict": "error",
            "findings": [{"tier": "critical", "issue": f"{judge_id} crashed: {type(e).__name__}: {e}", "fix": ""}],
            "measured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }


def _composite_score(r: dict) -> float | None:
    """Return a judge result's contribution to the composite minimum.

    pricing_math errors are hard failures — a missing pricing DOCX is a hard gate (Bug 3 fix).
    All other error/not_implemented verdicts are excluded from the composite minimum.
    """
    if r.get("judge_id") == "pricing_math" and r.get("verdict") == "error":
        return 0.0  # missing pricing DOCX is a disqualifier
    if r.get("verdict") in ("error", "not_implemented"):
        return None  # excluded from min
    return r.get("weighted_total", 0.0)


def run(rfp_id: str, judges_filter: list[str] | None = None) -> dict:
    chosen = JUDGES if not judges_filter else [(n, p) for n, p in JUDGES if n in judges_filter]
    results = [_try_score(name, path, rfp_id) for name, path in chosen]

    scores = [s for s in (_composite_score(r) for r in results) if s is not None]
    composite_total = min(scores, default=0.0)
    return {
        "rfp_id": rfp_id,
        "measured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "composite_weighted_total": round(composite_total, 2),
        "judges": results,
    }


def write_scorecard(rfp_id: str, scorecard: dict) -> Path:
    out_dir = judges_dir(rfp_id)
    p = out_dir / "scorecard.json"
    p.write_text(json.dumps(scorecard, indent=2))
    md = format_markdown(scorecard)
    (out_dir / "SCORECARD.md").write_text(md)
    return p


def format_markdown(sc: dict) -> str:
    lines = [
        f"# Deterministic Judge Scorecard — {sc['rfp_id']}",
        f"Measured: {sc['measured_at']}",
        f"Composite (lowest of judges): **{sc['composite_weighted_total']:.2f} / 5**",
        "",
        "| Judge | Score | Verdict | Findings |",
        "|---|---|---|---|",
    ]
    for r in sc["judges"]:
        findings_count = len(r.get("findings", []))
        lines.append(f"| `{r['judge_id']}` | {r.get('weighted_total', 0):.2f} | {r.get('verdict', '—')} | {findings_count} |")
    return "\n".join(lines) + "\n"


def one_line_summary(sc: dict) -> str:
    short_map = {
        "pii_leak": "PII",
        "unresolved_tokens": "U",
        "styling": "S",
        "formatting_alignment": "F",
        "compliance_coverage": "C",
        "pricing_math": "P",
        "past_perf_coverage": "PP",
        "named_personnel": "KP",
    }
    parts = []
    for r in sc["judges"]:
        sigil = short_map.get(r["judge_id"], r["judge_id"][:2])
        wt = r.get("weighted_total", 0)
        v = r.get("verdict", "—")
        if v in ("error", "not_implemented"):
            parts.append(f"{sigil}:—")
        else:
            parts.append(f"{sigil}:{wt:.1f}")
    composite = sc["composite_weighted_total"]
    return f"[proposal-ops] {sc['rfp_id']} · " + "/".join(parts) + f" · composite {composite:.2f}/5"


def emit_stop_summary(max_age_seconds: int = 90) -> int:
    """Print one-liner if a scorecard was modified in the last `max_age_seconds`."""
    if not OUT.exists():
        return 0
    now = time.time()
    fresh = []
    for p in OUT.glob("*/judges/scorecard.json"):
        try:
            if now - p.stat().st_mtime <= max_age_seconds:
                fresh.append(p)
        except FileNotFoundError:
            pass
    if not fresh:
        return 0
    # Latest first
    fresh.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    sc = json.loads(fresh[0].read_text())
    print(one_line_summary(sc))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rfp")
    ap.add_argument("--judges", help="Comma-separated subset (e.g., 'styling,unresolved_tokens')")
    ap.add_argument("--silent", action="store_true", help="Write file only; no stdout")
    ap.add_argument("--md", action="store_true", help="Print markdown summary to stdout")
    ap.add_argument("--json", action="store_true", help="Print JSON scorecard to stdout")
    ap.add_argument("--emit-stop-summary", action="store_true", help="Stop-hook mode: print one-liner if fresh scorecard")
    args = ap.parse_args()

    if args.emit_stop_summary:
        sys.exit(emit_stop_summary())

    if not args.rfp:
        ap.error("--rfp is required (unless --emit-stop-summary)")

    judges_filter = args.judges.split(",") if args.judges else None
    sc = run(args.rfp, judges_filter)
    path = write_scorecard(args.rfp, sc)

    if args.silent:
        return
    if args.json:
        print(json.dumps(sc, indent=2))
        return
    if args.md:
        print(format_markdown(sc))
        return
    # Default: one-liner + path
    print(one_line_summary(sc))
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
