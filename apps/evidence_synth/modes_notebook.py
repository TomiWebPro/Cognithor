from __future__ import annotations
"""evidence_synth modes_notebook (split from handler.py, issue #349)."""
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.evidence_synth._shared import *  # noqa: F401,F403

def _normalize_sources(raw, fallback, caps):
    data, _e = _as_list(raw)
    if not data:
        data = fallback if isinstance(fallback, list) else []
    out = []
    for item in data[:200]:
        if isinstance(item, dict) and _cap(item.get("url"), 300):
            out.append({"url": _cap(item.get("url"), 300), "title": _cap(item.get("title"), 120),
                        "claim": _cap(item.get("claim"), caps["max_chars"]),
                        "quote": _cap(item.get("quote"), caps["max_chars"]),
                        "tags": _cap(item.get("tags"), 120), "visited": bool(item.get("visited"))})
    return out
def _run_notebook(p, o, caps, state):
    sources = _normalize_sources(p.get("sources_json"), state.get("sources"), caps)
    original = [dict(s) for s in sources]
    op = str(o.get("nb_op") or p.get("nb_op") or "list").lower()
    ov = lambda k, d=None: o.get(k) if o.get(k) not in (None, "") else p.get(k, d)
    duplicate, draft, error = False, "", ""
    if op not in ("add", "visit", "remove", "list", "draft", "clear"):
        error = f"Unknown op: {op}"
    elif op == "add":
        url = _cap(ov("url") or p.get("claim") or "", 300)
        if not _canonical_url(url):
            error = "a valid http(s) url is required for nb_op=add"
        else:
            key = _canonical_url(url)
            match = next((i for i, s in enumerate(sources) if _canonical_url(s["url"]) == key), None)
            if match is not None:
                duplicate = True
                tags = _cap(ov("tags"), 120)
                if tags:
                    merged = [t.strip() for t in sources[match]["tags"].split(",") if t.strip()]
                    merged += [t.strip() for t in tags.split(",") if t.strip() and t.strip() not in merged]
                    sources[match]["tags"] = ",".join(merged)[:120]
            else:
                sources.append({"url": url, "title": _cap(ov("title"), 120),
                                "claim": _cap(ov("claim") or p.get("claim"), caps["max_chars"]),
                                "quote": _cap(ov("quote"), caps["max_chars"]),
                                "tags": _cap(ov("tags"), 120), "visited": False})
                if len(sources) > caps["max_sources"]:
                    sources = sources[-caps["max_sources"]:]
    elif op in ("visit", "remove"):
        idx = _int(ov("index"), 0, 0, 10 ** 9)
        if 1 <= idx <= len(sources):
            if op == "visit":
                sources[idx - 1]["visited"] = True
            else:
                sources.pop(idx - 1)
        else:
            error = f"index {idx} out of range (1..{len(sources)})"
    elif op == "clear":
        sources = []
    elif op == "draft":
        lines = [f"# {_cap(ov('draft_title'), 120) or 'Findings'}", ""]
        for i, s in enumerate(sources[:caps["max_sources"]], 1):
            lines += [f"[{i}] {s['title'] or '(untitled)'} — {s['url']}", f"    Claim: {s['claim'] or '(none)'}", ""]
        draft = truncate_text("\n".join(lines), max_chars=4000)[0]
    if error:
        sources = original
    total = len(sources)
    visited = sum(1 for s in sources if s["visited"])
    handoff, ht = _handoff({"mode": "cite", "sources_json": json.dumps(sources, ensure_ascii=False)})
    res = {"success": not error, "rows": sources, "sources": sources,
           "counts": {"total": total, "visited_count": visited}, "duplicate": duplicate,
           "next_unvisited": next((s["url"] for s in sources if not s["visited"]), ""),
           "draft": draft, "verdict": f"sources={total}", "handoff": handoff,
           "truncated": bool(ht or total > caps["max_sources"])}
    if error:
        res["error"] = error
    return res, ""
