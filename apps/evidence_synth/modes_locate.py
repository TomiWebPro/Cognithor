from __future__ import annotations
"""evidence_synth modes_locate (split from handler.py, issue #349)."""
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.evidence_synth._shared import *  # noqa: F401,F403

def _run_locate(p, o, caps, docs):
    claim = str(p.get("claim") or o.get("claim") or "")
    if not claim.strip():
        return None, "claim is required for locate"
    tr_docs, err = _ingest_docs(p.get("docs_json"), docs, caps)
    if err:
        return None, err
    if not docs:
        return None, "no docs cached (pass docs_json)"
    dmode, window = str(o.get("passage_mode", "sentence")).lower(), _int(o.get("window_chars", 420), 420, 80, 2000)
    min_score = _float(o.get("min_score", 0.15), 0.15, 0.0, 1.0)
    terms, phrases, numbers = _query_terms(claim)
    rows, scanned = [], 0
    for did, doc in list(docs.items())[:caps["max_docs"]]:
        for pos, passage in _passages(doc.get("text", ""), dmode, window, caps["max_chars"]):
            scanned += 1
            score, method, stance = _score_passage(terms, phrases, numbers, passage)
            if score >= min_score:
                rows.append({"doc_id": did, "passage": passage, "score": score,
                             "method": method, "stance_hint": stance, "position": pos})
            if len(rows) >= caps["max_rows"]:
                break
        if len(rows) >= caps["max_rows"]:
            break
    rows.sort(key=lambda r: -r["score"])
    rows = rows[:caps["max_rows"]]
    top = rows[0] if rows else None
    handoff, ht = (_handoff({"mode": "verify", "doc_id": top["doc_id"],
                             "quotes": [{"id": "p1", "quote": top["passage"]}],
                             "opts": {"match_mode": "loose"}}) if top else ("", False))
    return {"success": True, "rows": rows, "found": bool(rows),
            "counts": {"docs_scanned": min(len(docs), caps["max_docs"]),
                       "passages_scanned": scanned, "found": len(rows)},
            "top_passage": top["passage"] if top else "", "verdict": f"passages={len(rows)}",
            "handoff": handoff, "truncated": bool(tr_docs or scanned > _MAX_SEGMENTS or ht)}, ""
