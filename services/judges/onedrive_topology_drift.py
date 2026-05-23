"""onedrive_topology_drift — gate on OneDrive ↔ repo manifest alignment.

Validates that:
  - The 14 service categories in config/onedrive_structure.yml each have a parallel
    data/rfp_categories/<lowercase>.yml file
  - Each top-level OneDrive folder with `parallel_repo_dir` exists in the repo
  - Each top-level folder has either a seed README in data/seed_readmes/ OR is documented
    as gitignore_equivalent in the manifest
  - The known_drift entries in the manifest don't accumulate silently (each one is flagged)
"""
from __future__ import annotations
from pathlib import Path

from .base import JudgeResult, band, compute_weighted_total, REPO, DATA, CFG, load_yaml

WEIGHTS = {
    "categories_aligned": 0.40,
    "parallel_repo_dirs_exist": 0.20,
    "seed_readmes_present": 0.20,
    "known_drift_documented": 0.20,
}


def score(rfp_id: str) -> JudgeResult:
    """rfp_id ignored — this judge is RFP-agnostic, runs on every render."""
    findings = []
    manifest_path = CFG / "onedrive_structure.yml"
    if not manifest_path.exists():
        return JudgeResult(
            judge_id="onedrive_topology_drift",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="error",
            findings=[{"tier": "important",
                       "issue": "config/onedrive_structure.yml not found",
                       "fix": "Create the manifest (see HANDOFF.md for schema)."}],
        )
    manifest = load_yaml(manifest_path)

    # 1. Categories aligned: every service_categories entry has a parallel
    #    data/rfp_categories/<lowercase>.yml
    cats = manifest.get("service_categories", []) or []
    cats_dir = DATA / "rfp_categories"
    missing_cats = []
    for c in cats:
        expected = cats_dir / f"{c.lower()}.yml"
        if not expected.exists():
            missing_cats.append(c)
            findings.append({
                "tier": "important",
                "issue": f"Service category {c} listed in onedrive_structure.yml has no parallel data/rfp_categories/{c.lower()}.yml",
                "fix": f"Create data/rfp_categories/{c.lower()}.yml (use an existing manifest as template).",
            })
    if cats:
        cat_score = round((len(cats) - len(missing_cats)) / len(cats) * 5)
    else:
        cat_score = 0

    # 2. Parallel repo dirs exist for folders that declare them
    repo_dir_score = 5
    parallel_misses = 0
    for entry in manifest.get("top_level", []) or []:
        for key in ("parallel_repo_dir", "parallel_repo_dirs"):
            val = entry.get(key)
            if not val:
                continue
            paths = val if isinstance(val, list) else [val]
            for p in paths:
                # Strip dynamic templates like out/<rfp_id>/
                if "<" in p or "*" in p:
                    continue
                full = REPO / p.lstrip("/")
                if not full.exists():
                    parallel_misses += 1
                    findings.append({
                        "tier": "suggestion",
                        "issue": f"Manifest top_level '{entry['name']}' references parallel_repo_dir '{p}' which does not exist",
                        "fix": f"Create the directory or remove the parallel_repo_dir reference from the manifest.",
                    })
    if parallel_misses:
        repo_dir_score = max(0, 5 - parallel_misses)

    # 3. Seed READMEs: every top-level folder either has data/seed_readmes/<name>.md
    #    OR is marked gitignore_equivalent
    readme_dir = DATA / "seed_readmes"
    readme_score = 5
    missing_readmes = 0
    for entry in manifest.get("top_level", []) or []:
        if entry.get("gitignore_equivalent"):
            continue
        name = entry["name"]
        key = name.replace(" ", "_")
        if not (readme_dir / f"{key}.md").exists() and not (readme_dir / f"{name}.md").exists():
            missing_readmes += 1
            findings.append({
                "tier": "suggestion",
                "issue": f"No seed README for top-level folder '{name}' in data/seed_readmes/",
                "fix": f"Create data/seed_readmes/{key}.md describing the folder's purpose.",
            })
    if missing_readmes:
        readme_score = max(0, 5 - missing_readmes)

    # 4. Known drift documented: each known_drift entry has been seen by an operator,
    #    not silently accumulating. We flag every entry as a 'suggestion' finding so
    #    drift is visible, but don't penalise here unless count exceeds a threshold.
    drift_entries = manifest.get("known_drift", []) or []
    drift_score = 5 if len(drift_entries) <= 5 else max(0, 5 - (len(drift_entries) - 5))
    for d in drift_entries:
        findings.append({
            "tier": "suggestion",
            "issue": f"Known drift: {d.get('issue', '(unspecified)')}",
            "fix": d.get("action", "Resolve or document why this drift is acceptable."),
        })

    dim_scores = {
        "categories_aligned": cat_score,
        "parallel_repo_dirs_exist": repo_dir_score,
        "seed_readmes_present": readme_score,
        "known_drift_documented": drift_score,
    }
    weighted = compute_weighted_total(dim_scores, WEIGHTS)
    return JudgeResult(
        judge_id="onedrive_topology_drift",
        dim_scores=dim_scores,
        weighted_total=weighted,
        verdict=band(weighted),
        findings=findings,
        notes=f"categories={len(cats)} missing_categories={len(missing_cats)} known_drift_count={len(drift_entries)}",
    )
