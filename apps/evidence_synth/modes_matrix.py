from __future__ import annotations
"""evidence_synth modes_matrix (split from handler.py, issue #349)."""
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.evidence_synth._shared import *  # noqa: F401,F403

def _run_matrix(p, o, caps, state):
    data, err = _as_list(p.get("claims_json"))
    if err:
        return None, err
    if not data:
        data = state.get("questions") or []
    questions = []
    for item in data[:caps["max_rows"]]:
        if not isinstance(item, dict):
            continue
        inline = "evidence" not in item
        text = _cap((p.get("question") or o.get("question")) if inline else item.get("text"), caps["max_chars"])
        evid = data if inline else item.get("evidence")
        if not text:
            continue
        rows = []
        for e in (evid if isinstance(evid, list) else [])[:caps["max_evidence"]]:
            if isinstance(e, dict):
                stance = str(e.get("stance") or "supports").lower()
                rows.append({"claim": _cap(e.get("claim"), caps["max_chars"]),
                             "source": _cap(e.get("source"), caps["max_chars"]),
                             "stance": stance if stance in _STANCES else "neutral",
                             "confidence": _int(e.get("confidence"), 1, 0, 3)})
        questions.append({"text": text, "evidence": rows})
        if inline:
            break
    if not questions:
        return None, "no questions/evidence (pass claims_json or question)"
    conflicts, gaps, answered = [], [], 0
    for q in questions:
        ev = q["evidence"]
        if not ev:
            gaps.append(q["text"])
            continue
        by = {}
        for row in ev:
            slot = by.setdefault(row["claim"], {"supports": 0, "contradicts": 0})
            if row["stance"] in slot:
                slot[row["stance"]] += 1
        hit = False
        for claim, slot in by.items():
            if slot["supports"] and slot["contradicts"]:
                hit = True
                conflicts.append({"question": q["text"], "claim": claim, **slot})
        if not hit:
            answered += 1
    readiness = f"{answered}/{len(questions)}, conflicts={len(conflicts)}, gaps={len(gaps)}"
    return {"success": True, "rows": questions, "questions": questions,
            "counts": {"question_count": len(questions), "evidence_count": sum(len(q["evidence"]) for q in questions)},
            "conflicts": conflicts, "gaps": gaps, "readiness": readiness, "verdict": readiness,
            "truncated": len(data) > caps["max_rows"]}, ""
