"""auto_pipeline.py — Self-healing proposal pipeline loop.

Runs the full judge → audit → fix → render → repeat cycle until the composite
score reaches ACCEPTABLE_COMPOSITE or MAX_ITERATIONS is hit.

Each iteration:
  1. run_all        → scorecard.json            (deterministic judges)
  2. auto_fix       → auto_fix_report.json      (Python deterministic fixes)
  3. render         → Cyfi_Technical_Proposal.docx  (re-render after fixes)
  4. run_all        → scorecard.json            (re-score after render)
  5. audit_runner --plan → audit_plan.json      (plan LLM audit)
  6. [LLM] judge-orchestrator → AUDIT.md        (qualitative verification)
  7. audit_runner --merge → COMPOSITE_SCORECARD.md  (final scores)
  8. Check composite — loop or done

CLI:
  python -m services.judges.auto_pipeline --rfp <id>
  python -m services.judges.auto_pipeline --rfp <id> --skip-llm-audit
  python -m services.judges.auto_pipeline --rfp <id> --threshold 4.2
"""
from __future__ import annotations

import argparse
import datetime
import importlib
import json
import re
import subprocess
import sys
from pathlib import Path

REPO  = Path(__file__).resolve().parents[2]
VENV  = REPO / ".venv" / "bin" / "python"

ACCEPTABLE_COMPOSITE = 3.5  # override with --threshold
MAX_ITERATIONS = 5


def _run(args: list[str], capture: bool = False) -> tuple[int, str]:
    cmd = [str(VENV)] + args
    if capture:
        r = subprocess.run(cmd, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr
    else:
        r = subprocess.run(cmd)
        return r.returncode, ""


def _composite(rfp_id: str) -> float:
    """Read the latest composite score (post-audit if available, else deterministic)."""
    comp_path = REPO / "out" / rfp_id / "judges" / "COMPOSITE_SCORECARD.md"
    if comp_path.exists():
        m = re.search(r"Post-audit composite.*?\*\*([0-9.]+)", comp_path.read_text())
        if m:
            return float(m.group(1))
    sc_path = REPO / "out" / rfp_id / "judges" / "scorecard.json"
    if sc_path.exists():
        sc = json.loads(sc_path.read_text())
        return sc.get("composite_weighted_total", 0.0)
    return 0.0


def _pii_clean(rfp_id: str) -> bool:
    sc_path = REPO / "out" / rfp_id / "judges" / "scorecard.json"
    if not sc_path.exists():
        return True
    sc = json.loads(sc_path.read_text())
    for r in sc.get("judges", []):
        if r.get("judge_id") == "pii_leak" and r.get("weighted_total", 5) < 5.0:
            return False
    return True


def _fixes_applied(rfp_id: str) -> int:
    p = REPO / "out" / rfp_id / "judges" / "auto_fix_report.json"
    if not p.exists():
        return 0
    return json.loads(p.read_text()).get("fixes_applied", 0)


def _find_claude_bin() -> Path | None:
    """Locate the `claude` CLI binary. Returns None if not found."""
    import shutil
    # Check PATH first, then known install locations
    found = shutil.which("claude")
    if found:
        return Path(found)
    candidates = [
        Path.home() / ".npm-global" / "bin" / "claude",
        Path("/usr/local/bin/claude"),
        Path("/opt/homebrew/bin/claude"),
        Path.home() / ".local" / "bin" / "claude",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def _log(msg: str):
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[auto_pipeline {ts}] {msg}")


def run_pipeline(rfp_id: str, threshold: float, skip_llm_audit: bool, max_iter: int) -> dict:
    history = []
    iteration = 0

    while iteration < max_iter:
        iteration += 1
        _log(f"─── Iteration {iteration}/{max_iter} ───────────────────────────")

        # ── Step 1: Deterministic judges ─────────────────────────────────────
        _log("Step 1: running deterministic judges...")
        rc, _ = _run(["-m", "services.judges.run_all", "--rfp", rfp_id, "--silent"])
        if rc != 0:
            _log("ERROR: run_all failed — aborting")
            break

        # PII gate
        if not _pii_clean(rfp_id):
            _log("STOP: pii_leak < 5.0 — fix data layer before continuing")
            break

        pre_score = _composite(rfp_id)
        _log(f"Deterministic composite: {pre_score:.2f}/5")

        # ── Step 2: Deterministic fixes ──────────────────────────────────────
        _log("Step 2: applying deterministic fixes...")
        rc, out = _run(["-m", "services.judges.auto_fix", "--rfp", rfp_id], capture=True)
        fixes = _fixes_applied(rfp_id)
        _log(f"  {fixes} fix(es) applied (exit {rc})")
        for line in out.splitlines():
            if any(ch in line for ch in ("✓", "✗", "–", "!")):
                _log(f"  {line.strip()}")

        # ── Step 3: Re-render if fixes were applied ──────────────────────────
        if fixes > 0:
            _log("Step 3: re-rendering proposal after fixes...")
            rc, _ = _run(["-m", "services.render_proposal", "--rfp", rfp_id])
            if rc != 0:
                _log("ERROR: render_proposal failed — aborting")
                break

            # Re-score after render
            _log("Step 4: re-scoring after render...")
            rc, _ = _run(["-m", "services.judges.run_all", "--rfp", rfp_id, "--silent"])
            if rc != 0:
                _log("ERROR: run_all (post-render) failed — aborting")
                break
            post_render_score = _composite(rfp_id)
            _log(f"Post-render deterministic composite: {post_render_score:.2f}/5")
        else:
            _log("Step 3: no fixes applied — skipping re-render")
            post_render_score = pre_score

        # ── Steps 5-7: LLM audit pass ────────────────────────────────────────
        if not skip_llm_audit:
            _log("Step 5: generating audit plan...")
            rc, out = _run(["-m", "services.judges.audit_runner", "--rfp", rfp_id, "--plan"], capture=True)
            _log(out.strip().split("\n")[0] if out else "  plan written")

            # Check if any auditors were selected
            plan_path = REPO / "out" / rfp_id / "judges" / "audit_plan.json"
            if plan_path.exists():
                plan = json.loads(plan_path.read_text())
                n_auditors = len(plan.get("auditors_to_run", []))
                _log(f"  {n_auditors} auditor(s) queued")

                if n_auditors > 0:
                    audit_md = REPO / "out" / rfp_id / "judges" / "AUDIT.md"
                    # Invoke judge-orchestrator automatically via the Claude CLI.
                    # Falls back to interactive pause if the CLI is not found.
                    claude_bin = _find_claude_bin()
                    if claude_bin:
                        _log(f"Step 6: invoking judge-orchestrator via Claude CLI ({claude_bin.name})...")
                        prompt = (
                            f'run judge-orchestrator for {rfp_id}. '
                            f'REPO = {REPO}. '
                            f'Fan out auditors per the audit_plan.json parallel_groups, '
                            f'collect XML verdicts, write AUDIT.md, and print the one-line summary.'
                        )
                        rc_claude = subprocess.run(
                            [str(claude_bin), "--no-input", "-p", prompt],
                            cwd=str(REPO),
                        ).returncode
                        _log(f"  Claude CLI exited with code {rc_claude}")
                    else:
                        _log("Step 6: claude CLI not found — manual action required:")
                        _log(f'  Tell Claude: "run judge-orchestrator for {rfp_id}"')
                        _log("  Waiting... (press Enter when AUDIT.md is written)")
                        input("  > ")

                    if audit_md.exists():
                        _log("Step 7: merging audit results...")
                        rc, _ = _run(["-m", "services.judges.audit_runner", "--rfp", rfp_id, "--merge"])
                    else:
                        _log("  AUDIT.md not found — skipping merge, using pre-audit score")

        final_score = _composite(rfp_id)
        _log(f"Iteration {iteration} final composite: {final_score:.2f}/5  (threshold: {threshold})")

        history.append({
            "iteration": iteration,
            "pre_score": pre_score,
            "fixes_applied": fixes,
            "post_score": final_score,
        })

        if final_score >= threshold:
            _log(f"✓ Composite {final_score:.2f} ≥ {threshold} — ACCEPTABLE. Pipeline complete.")
            break

        if fixes == 0 and final_score < threshold:
            _log("No fixes applied and score still below threshold — escalating to operator.")
            _log("Manual action required: review COMPOSITE_SCORECARD.md and address remaining findings.")
            break

    else:
        _log(f"Max iterations ({max_iter}) reached — escalating to operator.")

    return {
        "rfp_id": rfp_id,
        "iterations": iteration,
        "final_composite": _composite(rfp_id),
        "threshold": threshold,
        "acceptable": _composite(rfp_id) >= threshold,
        "history": history,
    }


def main():
    ap = argparse.ArgumentParser(description="Self-healing proposal pipeline loop.")
    ap.add_argument("--rfp", required=True)
    ap.add_argument("--threshold", type=float, default=ACCEPTABLE_COMPOSITE,
                    help=f"Target composite score (default {ACCEPTABLE_COMPOSITE})")
    ap.add_argument("--skip-llm-audit", action="store_true",
                    help="Run Python steps only; skip judge-orchestrator agent pause")
    ap.add_argument("--max-iter", type=int, default=MAX_ITERATIONS,
                    help=f"Max iterations before escalating (default {MAX_ITERATIONS})")
    args = ap.parse_args()

    result = run_pipeline(args.rfp, args.threshold, args.skip_llm_audit, args.max_iter)

    print("\n" + "─" * 60)
    print(f"Pipeline result — {args.rfp}")
    print(f"  Final composite: {result['final_composite']:.2f} / 5")
    print(f"  Acceptable (≥{args.threshold}): {'YES' if result['acceptable'] else 'NO'}")
    print(f"  Iterations: {result['iterations']}")
    for h in result["history"]:
        print(f"  Iter {h['iteration']}: {h['pre_score']:.2f} → {h['post_score']:.2f} ({h['fixes_applied']} fix(es))")

    sys.exit(0 if result["acceptable"] else 1)


if __name__ == "__main__":
    main()
