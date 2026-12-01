from __future__ import annotations
"""evidence_synth modes_extract (split from handler.py, issue #349)."""
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.evidence_synth._shared import *  # noqa: F401,F403

def _run_extract(p, o, caps):
    text = str(p.get("text") or "")
    if not text.strip():
        return None, "no text to mine (pass 'text')"
    source, query = _cap(o.get("source") or p.get("claim") or "", caps["max_chars"]), _cap(o.get("query") or "", caps["max_chars"])
    clipped = truncate_text(text, max_chars=caps["max_text"])[0]
    qtok, keywords = _tokens(query), [k.strip().lower() for k in str(o.get("keywords", "")).split(",") if k.strip()]
    rows = []
    for pos, part in enumerate(_SENT_RE.split(clipped), 1):
        s = _cap(part, caps["max_sent"])
        if len(s) < caps["min_sent"]:
            continue
        low, score, why = s.lower(), 0, []
        def add(tag, pts):
            nonlocal score
            score += pts
            if tag not in why:
                why.append(tag)
        if qtok & _tokens(s):
            add("query", 2)
        if any(k in low for k in keywords):
            add("keyword", 2)
        if _NUMBER_RE.search(s):
            add("number", 2)
        if _CITATION_RE.search(s):
            add("citation", 2)
        if any(c in low for c in _HEDGE):
            add("hedge", 1)
        if pos <= 3:
            add("early", 1)
        if any(b in low for b in _BOILER):
            add("boilerplate", -3)
        rows.append({"text": s, "score": score, "why": "+".join(why) or "base", "index": pos})
    considered = len(rows)
    if str(o.get("dedupe", True)).lower() not in ("false", "0", "no", "off"):
        seen = {}
        for r in rows:
            k = _norm(r["text"])
            if k not in seen or r["score"] > seen[k]["score"]:
                seen[k] = r
        rows = list(seen.values())
    rows.sort(key=lambda r: (-r["score"], r["index"]))
    truncated = len(rows) > caps["max_claims"]
    rows = rows[:caps["max_claims"]]
    handoff, ht = _handoff({"mode": "locate", "claim": rows[0]["text"] if rows else "",
                            "docs_json": str(p.get("docs_json") or o.get("docs_json") or "[]")})
    return {"success": True, "rows": rows,
            "counts": {"claim_count": len(rows), "considered": considered, "source": source},
            "verdict": f"claims={len(rows)}", "handoff": handoff,
            "truncated": bool(truncated or ht)}, ""
