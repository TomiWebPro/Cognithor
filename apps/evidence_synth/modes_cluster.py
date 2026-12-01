from __future__ import annotations
"""evidence_synth modes_cluster (split from handler.py, issue #349)."""
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.evidence_synth._shared import *  # noqa: F401,F403

def _run_cluster(p, o, caps):
    data, err = _as_list(p.get("claims_json"))
    if err:
        return None, err
    claims, seen = [], set()
    for row in data[:caps["max_claims"]]:
        if not isinstance(row, dict):
            continue
        cid, text, source = _cap(row.get("id"), 120), _cap(row.get("text"), 2000), _cap(row.get("source"), 120)
        stance = str(row.get("stance") or "supports").lower()
        if not (cid and text and source) or cid in seen or stance not in _STANCES:
            continue
        seen.add(cid)
        claims.append({"id": cid, "text": text, "source": source, "stance": stance})
    if not claims:
        return None, "claims_json needs at least one valid claim (id, text, source)"
    threshold = _float(o.get("threshold", 0.55), 0.55, 0.0, 1.0)
    min_sources = _int(o.get("min_sources", 2), 2, 1, 10)
    groups = []
    for c in sorted(claims, key=lambda x: x["id"]):
        toks = _tokens(c["text"])
        for g in groups:
            if _similarity(g["tokens"], toks) >= threshold:
                g["members"].append(c)
                break
        else:
            groups.append({"tokens": toks, "members": [c]})
    rows, evidence_by = [], {}
    conf = {"corroborated": 0.8, "contested": 0.6, "single": 0.5}
    for idx, g in enumerate(groups):
        members = g["members"]
        rep = min(members, key=lambda c: c["id"])
        sources, stances = sorted({m["source"] for m in members}), sorted({m["stance"] for m in members})
        conflict = "supports" in stances and "contradicts" in stances
        verdict = "contested" if conflict else ("corroborated" if len(sources) >= min_sources else "single")
        score = round(sum(_similarity(g["tokens"], _tokens(m["text"])) for m in members) / len(members), 4)
        cid = f"k{idx + 1}"
        rows.append({"id": cid, "representative": _cap(rep["text"], caps["max_chars"]),
                     "member_ids": [m["id"] for m in members][:caps["max_members"]],
                     "sources": sources[:caps["max_members"]], "source_count": len(sources),
                     "stances": stances, "verdict": verdict, "conflict": conflict, "score": score})
        evidence_by[cid] = [{"text": _cap(m["text"], caps["max_chars"]), "source": m["source"],
                             "stance": m["stance"], "confidence": conf[verdict]}
                            for m in members[:caps["max_members"]]]
    rows.sort(key=lambda r: (-r["source_count"], -r["score"], r["id"]))
    truncated = len(claims) > caps["max_claims"] or len(rows) > caps["max_clusters"]
    rows = rows[:caps["max_clusters"]]
    vparams = [{"mode": "verdict", "claims_json": json.dumps(
        [{"name": r["id"], "claim": r["representative"], "evidence": evidence_by[r["id"]]}], ensure_ascii=False)}
        for r in rows]
    handoff, ht = _handoff(vparams[0] if vparams else {})
    return {"success": True, "rows": rows, "clusters": rows,
            "counts": {"claim_count": len(claims), "cluster_count": len(rows),
                       "corroborated_count": sum(1 for r in rows if r["verdict"] == "corroborated"),
                       "contested_count": sum(1 for r in rows if r["conflict"]),
                       "single_source_count": sum(1 for r in rows if r["source_count"] == 1)},
            "verdict_params": vparams, "verdict": f"clusters={len(rows)}",
            "handoff": handoff, "truncated": bool(truncated or ht)}, ""
