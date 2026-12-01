from __future__ import annotations
"""evidence_synth modes_cite (split from handler.py, issue #349)."""
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.evidence_synth._shared import *  # noqa: F401,F403

def _run_cite(p, o, caps):
    sources, err = _as_list(p.get("sources_json"))
    if err:
        return None, err
    claims, err = _as_list(p.get("claims_json"))
    if err:
        return None, err
    if not sources:
        return None, "sources_json must not be empty"
    style, dedupe_by = str(o.get("style", "numbered")).lower(), str(o.get("dedupe_by", "url")).lower()
    if style not in ("numbered", "footnote", "author_date"):
        return None, "bad style"
    if dedupe_by not in ("url", "title", "id"):
        return None, "bad dedupe_by"
    strip = _strip_set(o.get("strip_params", "utm_source,utm_medium,utm_campaign,utm_term,utm_content,#"))
    min_overlap = _int(o.get("min_overlap", 2), 2, 1, 6)
    kept, seen, truncated = [], {}, False
    for idx, raw in enumerate(sources[:200]):
        if not isinstance(raw, dict):
            continue
        sid, title, url = _cap(raw.get("id") or f"s{idx + 1}", 80), _cap(raw.get("title"), 400), _cap(raw.get("url"), 500)
        cu = _canonical_url(url, strip)
        keys = {"url": ("url:" + cu) if cu else "", "title": ("title:" + _norm(title)) if _norm(title) else "",
                "id": ("id:" + _norm(sid)) if _norm(sid) else ""}
        key = keys[dedupe_by] or next((v for v in keys.values() if v), "")
        if key and key in seen:
            continue
        if key:
            seen[key] = len(kept)
        kept.append({"id": sid, "title": title, "url": url,
                     "publisher": _cap(raw.get("publisher"), caps["max_chars"]),
                     "date": _cap(raw.get("date"), 60), "quote": _cap(raw.get("quote"), 400)})
        if len(kept) >= caps["max_sources"]:
            truncated = True
            break
    truncated = truncated or len(sources) > caps["max_sources"]
    if not kept:
        return None, "sources_json has no usable source"
    by_id = {}
    for key, i in seen.items():
        by_id.setdefault(key.split(":", 1)[-1], i)
        by_id.setdefault(kept[i]["id"], i)
    numbers, used = {}, {i: set() for i in range(len(kept))}
    def assign(i):
        if i not in numbers:
            numbers[i] = len(numbers) + 1
        return numbers[i]
    def toks(text):
        return {t for t in _TOKEN_RE.findall(str(text or "").lower()) if len(t) >= 4 and t not in _STOP}
    citations, uncited = [], []
    for item in claims[:caps["max_claims"]]:
        if not isinstance(item, dict):
            continue
        cid, text = _cap(item.get("id"), 80) or f"c{len(citations) + 1}", _cap(item.get("text"), caps["max_chars"])
        ids = item.get("source_ids") if isinstance(item.get("source_ids"), list) else []
        matched = []
        for value in ids:
            i = by_id.get(_cap(value, 80))
            if i is not None and i not in matched:
                matched.append(i)
        via = "explicit" if matched else ""
        if not matched and text:
            ct = toks(text)
            hits = [(i, len(ct & (toks(s["title"]) | toks(s["quote"])))) for i, s in enumerate(kept)]
            matched = [i for i, ov in sorted([h for h in hits if h[1] >= min_overlap], key=lambda x: (-x[1], x[0]))]
            via = "overlap" if matched else ""
        if matched:
            refs = [assign(i) for i in matched[:caps["max_refs"]]]
            for i in matched[:caps["max_refs"]]:
                used[i].add(cid)
            citations.append({"claim_id": cid, "claim_text": text, "refs": refs, "via": via})
        else:
            uncited.append({"claim_id": cid, "text": text,
                            "reason": "explicit source_ids not found" if ids else "no token overlap"})
    for i in range(len(kept)):
        if i not in numbers:
            numbers[i] = max(numbers.values(), default=0) + 1
    refs = []
    for i, s in enumerate(kept):
        missing = [f for f in ("title", "url", "date") if not s.get(f)]
        refs.append({"n": numbers[i], "source_id": s["id"], "label": s["title"] or s["id"],
                     "url": s["url"], "date": s["date"], "used_by_claims": sorted(used[i]),
                     "complete": not missing, "missing": missing})
    refs.sort(key=lambda r: r["n"])
    refs = refs[:caps["max_refs"]]
    incomplete = [{"n": r["n"], "missing": r["missing"]} for r in refs if not r["complete"]]
    unused = [{"source_id": s["id"], "title": s["title"]} for i, s in enumerate(kept) if not used[i]]
    ready = bool(claims) and not uncited and not incomplete
    if style == "footnote":
        lines = [f"[^{r['n']}]: {r['label']} — {r['url']}" for r in refs]
    elif style == "author_date":
        lines = [f"{r['label']} ({r['date'] or 'n.d.'}). {r['url']}" for r in refs]
    else:
        lines = [f"[{r['n']}] {r['label']} — {r['url']}" for r in refs]
    refs_block = truncate_text("\n".join(lines), max_chars=4000)[0]
    handoff, ht = _handoff({"app": "answer", "stage": "draft", "params": {"appendix": "References",
                                                              "refs_block": refs_block, "ready": ready}})
    return {"success": True, "rows": refs, "references": refs, "citations": citations,
            "counts": {"source_count": len(kept), "claim_count": min(len(claims), caps["max_claims"]),
                       "ref_count": len(refs), "cited_claim_count": len(citations),
                       "uncited_count": len(uncited), "unused_count": len(unused),
                       "incomplete_count": len(incomplete)},
            "uncited_claims": uncited, "unused_sources": unused, "incomplete": incomplete,
            "ready": bool(ready), "refs": refs_block, "verdict": f"refs={len(refs)}",
            "handoff": handoff, "truncated": bool(truncated or ht)}, ""
