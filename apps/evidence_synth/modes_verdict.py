from __future__ import annotations
"""evidence_synth modes_verdict (split from handler.py, issue #349)."""
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.evidence_synth._shared import *  # noqa: F401,F403

def _run_verdict(p, o, caps):
    data, err = _as_list(p.get("claims_json"))
    if err:
        return None, err
    min_evidence = _int(o.get("min_evidence", 2), 2, 1, 10)
    threshold = _float(o.get("support_threshold", 0.15), 0.15, 0.0, 1.0)
    rows = []
    for item in data[:caps["max_rows"]]:
        if not isinstance(item, dict):
            continue
        evid = item.get("evidence") if isinstance(item.get("evidence"), list) else []
        sup = [e for e in evid if isinstance(e, dict) and str(e.get("stance", "")).lower() == "supports"]
        con = [e for e in evid if isinstance(e, dict) and str(e.get("stance", "")).lower() == "contradicts"]
        directional = len(sup) + len(con)
        if directional == 0:
            verdict, confidence, margin, ready, reason = "uncertain", 0.0, 0.0, False, "no_directional_evidence"
        else:
            w = lambda pool: sum(_float(e.get("confidence"), 0.5, 0.0, 1.0) for e in pool)
            sup_w, con_w = round(w(sup), 6), round(w(con), 6)
            total = sup_w + con_w
            margin = round((sup_w - con_w) / total, 6) if total else 0.0
            confidence = round(total / directional, 3)
            if directional < min_evidence:
                verdict, reason, ready = "uncertain", "insufficient_evidence", False
            elif margin >= threshold:
                verdict, reason, ready = "supported", "margin", True
            elif margin <= -threshold:
                verdict, reason, ready = "refuted", "margin", True
            else:
                verdict, reason, ready = "uncertain", "margin_too_small", False
        cites = []
        for stance, pool in (("supports", sup), ("contradicts", con)):
            if pool:
                e = max(pool, key=lambda x: _float(x.get("confidence"), 0.5, 0.0, 1.0))
                cites.append({"source": _cap(e.get("source"), caps["max_chars"]), "stance": stance,
                              "confidence": _float(e.get("confidence"), 0.5, 0.0, 1.0)})
        rows.append({"name": _cap(item.get("name") or item.get("id"), 60), "claim": _cap(item.get("claim"), 400),
                     "verdict": verdict, "confidence": confidence, "margin": round(margin, 3),
                     "reason": reason, "ready": ready, "evidence_count": len(evid), "citations": cites,
                     "rationale": f"{len(sup)} support(s), {len(con)} contradict(s); margin={margin:+.2f}"})
    if not rows:
        return None, "claims_json needs at least one claim with evidence"
    handoff, ht = _handoff({"mode": "cite", "claims_json": json.dumps(rows, ensure_ascii=False)})
    return {"success": True, "rows": rows, "verdicts": rows,
            "counts": {"verdict_count": len(rows),
                       "supported": sum(1 for r in rows if r["verdict"] == "supported"),
                       "refuted": sum(1 for r in rows if r["verdict"] == "refuted"),
                       "uncertain": sum(1 for r in rows if r["verdict"] == "uncertain")},
            "ready": all(r["ready"] for r in rows), "verdict": "verdicts complete",
            "handoff": handoff, "truncated": bool(ht or len(data) > caps["max_rows"])}, ""
