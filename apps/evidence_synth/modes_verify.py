from __future__ import annotations
"""evidence_synth modes_verify (split from handler.py, issue #349)."""
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.evidence_synth._shared import *  # noqa: F401,F403

def _run_verify(p, o, caps, docs):
    tr_docs, err = _ingest_docs(p.get("docs_json"), docs, caps)
    if err:
        return None, err
    raw = p.get("quotes")
    if raw in (None, "") and o.get("quote"):
        raw = [{"id": o.get("quote_id", "q1"), "quote": o["quote"]}]
    quote_rows, err = _as_list(raw)
    if err:
        return None, err
    quote_rows = [q for q in quote_rows if isinstance(q, dict) and str(q.get("quote") or "").strip()][:caps["max_quotes"]]
    if not quote_rows:
        return None, "no quotes to verify (pass quotes)"
    did = _cap(o.get("doc_id") or p.get("doc_id") or "", 120)
    if did:
        if did not in docs:
            return None, f"unknown doc_id {did!r}"
        source = docs[did].get("text", "")
    else:
        source = str(p.get("text") or "")
        if not source.strip():
            return None, "pass doc_id (cached doc) or text (inline source)"
    mode = str(o.get("match_mode", "loose")).lower()
    if mode not in ("strict", "loose", "token"):
        return None, f"bad match_mode {mode!r} (want strict|loose|token)"
    window = _int(o.get("window", 40), 40, 10, 200)
    min_sim = _float(o.get("min_similarity", 0.6), 0.6, 0.0, 1.0)
    checks = []
    for q in quote_rows:
        c = _match(source, str(q["quote"]), mode, window, min_sim, caps["max_chars"])
        c["id"] = _cap(q.get("id") or f"q{len(checks) + 1}", 80)
        checks.append(c)
    grounded = sum(1 for c in checks if c["grounded"])
    lowest = min((c["similarity"] for c in checks if c["grounded"]), default=None)
    return {"success": True, "rows": checks, "checks": checks,
            "counts": {"total": len(checks), "grounded_count": grounded,
                       "ungrounded_count": len(checks) - grounded},
            "all_grounded": bool(grounded == len(checks)), "lowest_similarity": lowest,
            "verdict": f"grounded={grounded}/{len(checks)}", "truncated": bool(tr_docs)}, ""
