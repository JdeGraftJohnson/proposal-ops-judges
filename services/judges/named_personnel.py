"""named_personnel — only the proposed cstaff ids (from rfp_structure.proposed_personnel)
must resolve to names in the gitignored personnel_key.yml AND appear in the technical DOCX.
Loading all 7 cstaff profiles for every RFP regardless of proposal scope is Bug 2."""
from __future__ import annotations
from .base import JudgeResult, band, compute_weighted_total, technical_docx_path, extract_docx_text, DATA, CFG, load_yaml, load_rfp

WEIGHTS = {
    "all_kp_names_present": 0.70,
    "named_signatory_present": 0.30,
}


def score(rfp_id: str) -> JudgeResult:
    rfp = load_rfp(rfp_id)
    text = extract_docx_text(technical_docx_path(rfp_id))
    findings = []

    kp_dir = DATA / "key_personnel"
    if not kp_dir.exists():
        return JudgeResult(
            judge_id="named_personnel",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="error",
            findings=[{"tier": "critical", "issue": "data/key_personnel/ missing", "fix": "Seed key personnel YAMLs."}],
        )

    # Scope to only the personnel proposed for this specific RFP (Bug 2 fix).
    # If proposed_personnel is not set, return not_implemented rather than false-positives.
    proposed = rfp.get("proposed_personnel", [])
    if not proposed:
        return JudgeResult(
            judge_id="named_personnel",
            dim_scores={k: 0 for k in WEIGHTS},
            weighted_total=0.0,
            verdict="not_implemented",
            findings=[{
                "tier": "info",
                "issue": f"proposed_personnel list not set in rfp_structures/{rfp_id}.yml",
                "fix": "Add proposed_personnel: [cstaff_NNN, ...] to scope this judge to the named team.",
            }],
        )

    kp_files = [kp_dir / f"{p}.yml" for p in proposed if (kp_dir / f"{p}.yml").exists()]
    cstaff_ids = [load_yaml(p).get("id", "") for p in kp_files]
    cstaff_ids = [i for i in cstaff_ids if i]

    missing_files = [p for p in proposed if not (kp_dir / f"{p}.yml").exists()]
    for m in missing_files:
        findings.append({
            "tier": "important",
            "issue": f"proposed_personnel entry '{m}' has no matching data/key_personnel/{m}.yml",
            "fix": f"Create data/key_personnel/{m}.yml or remove from proposed_personnel list.",
        })

    name_map: dict[str, str] = {}
    key_path = CFG / "personnel_key.yml"
    if key_path.exists():
        raw = load_yaml(key_path) or {}
        for pid, e in (raw.get("entries") or {}).items():
            if e.get("name"):
                name_map[pid] = e["name"]
    else:
        findings.append({
            "tier": "important",
            "issue": "config/personnel_key.yml not found — cstaff IDs cannot resolve to names",
            "fix": "Create config/personnel_key.yml with `entries: { cstaff_NNN: { name: ... } }`. File is gitignored.",
        })

    unmapped = [cid for cid in cstaff_ids if cid not in name_map]
    for u in unmapped:
        findings.append({
            "tier": "important",
            "issue": f"cstaff id '{u}' has no entry in config/personnel_key.yml",
            "fix": f"Add an entries.{u} block with name + resume_source.",
        })

    names = [name_map[cid] for cid in cstaff_ids if cid in name_map]
    found = [n for n in names if n in text]
    missing = [n for n in names if n not in text]
    if names:
        kp_score = round(len(found) / len(names) * 5)
    else:
        kp_score = 0
    for m in missing:
        findings.append({
            "tier": "important",
            "issue": f"Key-personnel name '{m}' not cited in technical DOCX",
            "fix": "Confirm key_personnel loop in template renders all loaded YAMLs; name resolution happens via load_personnel_key() in render_proposal.py.",
        })

    # Signatory — check cyfi.yml signatory appears
    from .base import load_client
    client = load_client()
    sig = (client.get("contact") or {}).get("primary_signatory", "")
    if sig:
        sig_score = 5 if sig in text else 0
        if sig not in text:
            findings.append({
                "tier": "critical",
                "issue": f"Primary signatory '{sig}' from cyfi.yml not present in DOCX",
                "fix": "Verify Letter of Submittal block resolves {{ primary_signatory }}.",
            })
    else:
        sig_score = 0
        findings.append({"tier": "important", "issue": "cyfi.yml has no primary_signatory configured",
                         "fix": "Set contact.primary_signatory in config/client_profiles/cyfi.yml."})

    dim_scores = {
        "all_kp_names_present": kp_score,
        "named_signatory_present": sig_score,
    }
    weighted = compute_weighted_total(dim_scores, WEIGHTS)
    return JudgeResult(
        judge_id="named_personnel",
        dim_scores=dim_scores,
        weighted_total=weighted,
        verdict=band(weighted),
        findings=findings,
        notes=f"proposed={len(proposed)} cstaff_found={len(cstaff_ids)} resolved={len(names)} in_docx={len(found)} unmapped={len(unmapped)} signatory={'present' if sig in text else 'missing'}",
    )
