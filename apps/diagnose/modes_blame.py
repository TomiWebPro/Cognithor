from __future__ import annotations
"""diagnose modes_blame: _mode_blame (split from handler.py, issue #349)."""
import ast, json, math, os, re, textwrap
from collections import Counter
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import resolve_fs_path
from core.app.app_manager import AppHandler

from apps.diagnose._shared import *  # noqa: F401,F403
from apps.diagnose.modes_report import _tokens

def _mode_blame(p, rows, top_k, n, recency_weight):
    commits, err = _as_list(p.get("commits_json"), "commits_json")
    if err:
        return _fail("blame", err)
    if not commits or len(commits) > _INPUT_CAP:
        return _fail("blame", "commits_json must be 1..200 rows" if not commits else f"commits_json has {len(commits)} rows (max {_INPUT_CAP})")
    ev = _evidence(p)
    suspect = str(ev.get("suspect_file") or _opts(p).get("suspect_file") or "")
    symbol = str(ev.get("suspect_symbol") or _opts(p).get("suspect_symbol") or "")
    sus_tokens = _tokens(suspect + " " + symbol)
    ftokens = _tokens(ev.get("tokens") or ev.get("symptoms") or "") | _tokens(ev.get("signature") or "") | sus_tokens
    commits = [c for c in commits if isinstance(c, dict)][:min(rows, 50)]
    if not commits:
        return _fail("blame", "no usable commit rows")
    dates = [str(c.get("date") or "") for c in commits]
    order = sorted(range(len(commits)), key=lambda i: (dates[i], i))
    rec = {i: round(rank / max(1, len(commits) - 1), 4) for rank, i in enumerate(order)}
    scored = []
    for i, c in enumerate(commits):
        blob = str(c.get("message") or "") + " " + " ".join(str(f) for f in (c.get("files") or []))
        tok, path = len(ftokens & _tokens(blob)), (1 if any(t in blob.lower() for t in sus_tokens) else 0)
        score = (tok + path) / max(1, len(ftokens)) * (1 - recency_weight) + rec[i] * recency_weight
        scored.append({"hash": str(c.get("hash") or f"commit#{i + 1}"), "score": round(max(0.0, min(1.0, score)), 4),
                       "date": dates[i], "message": _cap(c.get("message"), n),
                       "signals": {"token_matches": tok, "path_match": path, "recency": rec[i]}})
    scored.sort(key=lambda r: (-r["score"], r["hash"]))
    candidates = scored[:top_k]
    tie = len(scored) > 1 and abs(scored[0]["score"] - scored[1]["score"]) < 0.05
    top = candidates[0]["hash"] if candidates else ""
    return {"success": True, "mode": "blame", "verdict": f"scored={len(scored)} top={top or 'none'}",
            "counts": {"scored_count": len(scored)}, "candidates": candidates, "rows": candidates,
            "top_commit": top, "tie": tie,
            "git_diff_hint": _paste({"operation": "diff", "commit": top}) if top else "",
            "truncated": len(commits) > 50,
            "past_action_summary": f"diagnose blame: scored {len(scored)} top={top or 'none'} tie={tie}"}
# ------------------------------ dispatch ------------------------------
