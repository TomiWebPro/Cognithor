"""Unified evidence-synthesis app (evidence_synth SPLIT A fold): one offline,
read-only tab-state app folding claim_extract/evidence_passage/grounding_check/
source_notebook/evidence_matrix/claim_cluster/claim_verdict/citation_builder
into `mode` extract|locate|verify|notebook|matrix|cluster|verdict|cite. Four
shared internals, one copy: doc-cache (locate+verify), stance fold (matrix+
verdict), token-overlap core (extract+cluster), canonical-URL (notebook+cite).
Stdlib only; no execution/writes/network; last report echoes to own tab.
"""
from __future__ import annotations
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler
_APP_ID = "evidence_synth"
_MODES = ("extract", "locate", "verify", "notebook", "matrix", "cluster", "verdict", "cite")
_STATE_KEY = "doc_state"
_INTERFACE_LINES = 50
_HANDOFF = 900
_STANCES = {"supports", "contradicts", "neutral"}
_EMPTY_HINT = 'Not executed yet. Run execute with {"mode":"extract","text":"..."}.'
_STATE: dict[str, dict] = {}
_WORD_RE = re.compile(r"\w+")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_SENT_RE = re.compile(r"[.!?\n]+")
_PHRASE_RE = re.compile(r'"([^"]{1,120})"|\'([^\']{1,120})\'')
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_CITATION_RE = re.compile(r"(\[\d+\]|\(\d{4}\)|et\s+al\.?)", re.I)
_NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:%|percent|kg|km|mi|m|s|h|days?|months?|years?|\$|usd)\b", re.I)
_CUE_RE = re.compile(r"\b(because|therefore|shows?|indicates?|found|concluded|reports?|due)\b", re.I)
_NEG_RE = re.compile(r"\b(no|not|never|however|although|refutes?|contradicts?|declined?|fell)\b", re.I)
_HEDGE = ("however", "but", "despite", "suggests", "may", "significant")
_BOILER = ("cookie", "subscribe", "sign up", "all rights reserved")
_STOP = frozenset("the a an and or of to in on for with is are was were be been this that it as by from at we our they their he she its which what who when where all any some more most than then also not no but if can could would should has have had do does did each other such into over under about".split())
_TRACKING = {"fbclid", "gclid", "dclid", "msclkid", "igshid", "mc_cid", "mc_eid", "ref", "ref_src", "source"}
_MAX_SEGMENTS = 300
# --- generic helpers --------------------------------------------------------
def _cap_ex(v, n):
    if v is None:
        return "", False
    out, tr, _ = truncate_text(" ".join(str(v).split()), max_chars=n, marker="")
    return out, bool(tr)
def _cap(v, n):
    return _cap_ex(v, n)[0]
def _norm(v):
    # Field/dedupe-key normalization: casefold (not lower) so dedupe keys agree
    # with `answer._norm_id` and the requested `_lib` `norm_key` helper (issue #121).
    return " ".join(str(v or "").casefold().split())
def _int(v, d, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        n = int(d)
    return max(lo, min(hi, n))
#201: local stand-in for gate-owned apps/_lib/params.py::coerce_float (NaN/±inf guard + clamp).
def _float(v, d, lo, hi):
    try:
        f = float(v)
    except (TypeError, ValueError):
        f = float(d)
    if f != f or math.isinf(f):
        f = float(d)
    return max(lo, min(hi, f))
def _as_list(raw):
    if raw in (None, ""):
        return [], ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return [], "value must be a valid JSON list"
    return (data, "") if isinstance(data, list) else ([], "value must be a JSON list")
def _as_obj(raw):
    if raw in (None, ""):
        return {}, ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return {}, "value must be a valid JSON object"
    return (data, "") if isinstance(data, dict) else ({}, "value must be a JSON object")
#206: local stand-in for gate-owned apps/_lib/output.py::capped_json (JSON dump + char cap + truncation flag).
def _handoff(obj):
    out, tr, _ = truncate_text(json.dumps(obj, ensure_ascii=False), max_chars=_HANDOFF, marker="")
    return out, bool(tr)
def _load_state(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        return _as_obj(raw)[0]
    return {}
def _empty_state():
    return {"has_executed": False, "last_mode": "extract", "last_op": "run",
            "last_error": "", "truncated": False, "docs": {}, "sources": [],
            "questions": [], "last": {}}
def _opts(p, config):
    o = _as_obj(p.get("opts_json"))[0]
    if isinstance(config, dict):
        o.update(config)
    return o
# #159 stand-in: gate lands apps/_lib/state.py::row_get; drop local copy.
def _row_get(row, key: str, default=None):
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default
def _tab_state(ctx, agent_id, tab_label):
    if not agent_id:
        return {}
    # Issue #196: read own tab state via the sanctioned context accessor
    # (AppHandlerContext.list_open_tabs) instead of private _svc raw SQL.
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=40) or []
    except Exception:
        rows = []
    for row in (rows or []):
        try:
            aid, label = str(_row_get(row, "app_id", "") or ""), str(_row_get(row, "tab_label", "") or "")
            raw = _row_get(row, "params", None)
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if aid != _APP_ID or (tab_label and label and label != tab_label) or not isinstance(params, dict):
            continue
        stored = _load_state(params.get(_STATE_KEY))
        if stored:
            return stored
    return {}
def _app_config_from(p, handler):
    c = p.get("_app_config")
    if isinstance(c, dict):
        return c
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(p.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}
# --- shared internal 1: token-overlap core (extract + cluster) -------------
# #233: local stand-in for gate-owned apps/_lib/text.py::word_tokens
def _tokens(text):
    folded = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return frozenset(t for t in _TOKEN_RE.findall(folded) if len(t) > 1 and t not in _STOP)
def _similarity(a, b):
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    union = len(a | b)
    return round(len(a & b) / union, 4) if union else 0.0
# --- shared internal 2: canonical-URL helper (notebook + cite) -------------
def _strip_set(value):
    return {k for k in (p.strip().lower() for p in str(value or "").split(",")) if k and k != "#"}
def _canonical_url_core(value, strip, max_chars: int) -> str:
    """Strict canonical-URL core (issue #151 stand-in).

    Byte-identical to research_loop's local core until gate lands
    apps._lib.url.canonical_url (issue #151). Per-app policy (default strip
    set + cap) stays at the call sites.
    """
    try:
        parts = urlsplit(str(value or "").strip())
        if parts.scheme.lower() not in ("http", "https"):
            return ""
        host = (parts.hostname or "").lower().rstrip(".")
        if not host:
            return ""
        pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if not k.lower().startswith("utm_") and k.lower() not in strip]
        netloc, port = host, parts.port
        if port and not ((parts.scheme.lower() == "http" and port == 80) or
                         (parts.scheme.lower() == "https" and port == 443)):
            netloc = f"{host}:{port}"
        norm = f"{parts.scheme.lower()}://{netloc}{(parts.path or '').rstrip('/')}"
        query = urlencode(pairs)
        return (norm + ("?" + query if query else ""))[:max_chars]
    except (ValueError, TypeError):
        return ""


def _canonical_url(value, strip=None):
    return _canonical_url_core(value, _TRACKING if strip is None else strip, 500)
# --- shared internal 3: stance fold (matrix + verdict) ---------------------
def _fold_stances(evidence):
    def count(v):
        return sum(1 for e in evidence if _cap(e.get("stance"), 20).lower() == v)
    return {v: count(v) for v in ("supports", "contradicts", "neutral")}
# --- shared internal 4: doc-cache (locate + verify) ------------------------
def _ingest_docs(raw, docs, caps):
    data, err = _as_list(raw)
    if err:
        return True, err
    truncated = False
    for item in data[:200]:
        if not isinstance(item, dict):
            continue
        did, dtr = _cap_ex(item.get("doc_id") or item.get("id"), 120)
        txt, ctr = _cap_ex(item.get("text"), caps["doc_chars"])
        truncated = truncated or dtr or ctr
        if did and txt:
            docs[did] = {"text": txt, "url": _cap(item.get("url"), 500)}
    if len(docs) > caps["max_docs"]:
        for k in list(docs)[:-caps["max_docs"]]:
            docs.pop(k, None)
        truncated = True
    return truncated, ""
def _query_terms(claim):
    terms = [t for t in _WORD_RE.findall(claim.lower()) if t and t not in _STOP]
    if not terms:
        terms = [t for t in _WORD_RE.findall(claim.lower()) if t]
    phrases = []
    for m in _PHRASE_RE.finditer(claim):
        phrase = " ".join((m.group(1) or m.group(2) or "").lower().split())
        if phrase and phrase not in phrases:
            phrases.append(phrase)
    return list(dict.fromkeys(terms))[:12], phrases[:8], _NUM_RE.findall(claim)[:8]
def _passages(text, mode, window, max_chars):
    segs = []
    if mode == "window":
        pos = 0
        while pos < len(text) and len(segs) < _MAX_SEGMENTS:
            chunk = text[pos:pos + window].strip()
            if chunk:
                segs.append((pos, _cap(chunk, max_chars)))
            pos += max(1, window // 2)
    else:
        cursor = 0
        for part in _SENT_RE.split(text):
            idx = text.find(part, cursor) if part else -1
            if part and part.strip():
                segs.append((idx if idx >= 0 else cursor, _cap(part.strip(), max_chars)))
            if idx >= 0:
                cursor = idx + len(part)
            if len(segs) >= _MAX_SEGMENTS:
                break
    return segs
def _score_passage(terms, phrases, numbers, passage):
    low = passage.lower()
    matched = [t for t in terms if t in set(_WORD_RE.findall(low))]
    ts = round(0.6 * (len(matched) / len(terms) if terms else 0.0), 4)
    ps, ns, cs = (0.4 if any(p in low for p in phrases) else 0.0,
                  0.3 if any(n in passage for n in numbers) else 0.0,
                  0.25 if _CUE_RE.search(low) else 0.0)
    neg = any(_NEG_RE.search(low[max(0, m.start() - 60):m.end() + 60])
              for t in matched for m in re.finditer(re.escape(t), low))
    score = round(max(0.0, min(1.0, ts + ps + ns + cs - (0.35 if neg else 0.0))), 4)
    method = max((("token_overlap", ts), ("phrase", ps), ("number", ns), ("cue", cs)), key=lambda kv: kv[1])[0]
    return score, method, ("contradicts" if neg else "supports")
def _fold_chars(text):
    out, imap, prev_ws = [], [], False
    for i, ch in enumerate(str(text or "")):
        if unicodedata.category(ch).startswith("P") or ch.isspace():
            if not prev_ws:
                out.append(" ")
                imap.append(i)
                prev_ws = True
            continue
        for d in unicodedata.normalize("NFKC", ch).casefold():
            if d.isspace():
                if not prev_ws:
                    out.append(" ")
                    imap.append(i)
                    prev_ws = True
                continue
            out.append(d)
            imap.append(i)
            prev_ws = False
    return "".join(out), imap
def _fold(text):
    return _fold_chars(text)[0].strip()
def _snippet(text, pos, n):
    if pos < 0:
        return ""
    pos = min(pos, max(0, len(text) - 1))
    return text[max(0, pos - n // 4):pos + n]
def _match(source, quote, mode, window, min_sim, max_chars):
    def row(grounded, method, sim, pos, snip, reason):
        return {"quote": _cap(quote, max_chars), "grounded": bool(grounded), "method": method,
                "similarity": round(float(sim), 2), "position": int(pos) if pos is not None else -1,
                "matched_snippet": snip, "reason": reason}
    if mode == "strict":
        pos = source.find(quote)
        return row(pos >= 0, mode, 1.0 if pos >= 0 else 0.0, pos,
                   _snippet(source, pos, max_chars) if pos >= 0 else "",
                   "exact substring match" if pos >= 0 else "not found (exact substring)")
    folded, imap = _fold_chars(source)
    needle = _fold(quote)
    if mode == "loose":
        if not needle:
            return row(False, mode, 0.0, -1, "", "empty quote after folding")
        f = folded.find(needle)
        if f < 0:
            return row(False, mode, 0.0, -1, "", "not found (folded substring)")
        pos = imap[f] if f < len(imap) else 0
        return row(True, mode, 1.0, pos, _snippet(source, pos, max_chars), "folded substring match")
    qtoks = _WORD_RE.findall(needle)
    if not qtoks:
        return row(False, mode, 0.0, -1, "", "empty quote after tokenization")
    qset, spans = set(qtoks), list(_WORD_RE.finditer(folded))
    best, bs, be = -1.0, -1, -1
    if len(spans) <= window:
        u = qset | {m.group() for m in spans}
        best = (len(qset & u) / len(u)) if u else 0.0
        bs, be = (spans[0].start(), spans[-1].end()) if spans else (-1, -1)
    else:
        for i in range(0, len(spans) - window + 1):
            chunk = spans[i:i + window]
            u = qset | {m.group() for m in chunk}
            sim = (len(qset & u) / len(u)) if u else 0.0
            if sim > best:
                best, bs, be = sim, chunk[0].start(), chunk[-1].end()
    pos = imap[bs] if 0 <= bs < len(imap) else 0
    return row(best >= min_sim, mode, max(0.0, best), pos, _snippet(source, pos, max_chars),
               f"token overlap {max(0.0, best):.2f} {'>=' if best >= min_sim else '<'} {min_sim:.2f}")

# ============================== MODES =====================================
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
    handoff, ht = _handoff({"app": "answer_draft", "params": {"appendix": "References",
                                                              "refs_block": refs_block, "ready": ready}})
    return {"success": True, "rows": refs, "references": refs, "citations": citations,
            "counts": {"source_count": len(kept), "claim_count": min(len(claims), caps["max_claims"]),
                       "ref_count": len(refs), "cited_claim_count": len(citations),
                       "uncited_count": len(uncited), "unused_count": len(unused),
                       "incomplete_count": len(incomplete)},
            "uncited_claims": uncited, "unused_sources": unused, "incomplete": incomplete,
            "ready": bool(ready), "refs": refs_block, "verdict": f"refs={len(refs)}",
            "handoff": handoff, "truncated": bool(truncated or ht)}, ""

# ============================== DISPATCH ===================================
_RUNNERS = {"extract": _run_extract, "locate": _run_locate, "verify": _run_verify,
            "notebook": _run_notebook, "matrix": _run_matrix, "cluster": _run_cluster,
            "verdict": _run_verdict, "cite": _run_cite}
def _fail(mode, op, err, state):
    new = dict(state)
    new.update({"has_executed": True, "last_mode": mode, "last_op": op, "last_error": err})
    return {"success": False, "mode": mode, "op": op, "verdict": "error", "rows": [],
            "error": err, "truncated": False, "_state": new,
            "past_action_summary": f"evidence_synth failed: {err}"}
def _caps(p, config):
    def g(k, d, lo, hi):
        return _int(p.get(k, config.get(k, d)), d, lo, hi)
    return {"max_chars": g("max_chars", 240, 1, 1000), "max_rows": g("max_rows", 20, 1, 100),
            "max_docs": g("max_docs", 30, 1, 30), "max_text": 60000, "max_sent": 1000, "min_sent": 40,
            "max_claims": min(g("max_claims", 20, 1, 40), g("max_rows", 20, 1, 100)),
            "max_sources": min(g("max_sources", 20, 1, 40), g("max_rows", 20, 1, 100)),
            "max_quotes": g("max_quotes", 20, 1, 50), "doc_chars": g("doc_chars", 2000, 1, 20000),
            "max_evidence": g("max_evidence", 25, 1, 50), "max_clusters": g("max_clusters", 25, 1, 60),
            "max_members": g("max_members", 8, 1, 20), "max_refs": g("max_refs", 20, 1, 40)}
def execute_evidence_synth(p, config, state):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    for key in ("docs", "sources", "questions"):
        if not isinstance(state.get(key), (dict, list)):
            state[key] = {} if key == "docs" else []
    mode, op = str(p.get("mode") or "extract").strip().lower(), str(p.get("op") or "run").strip().lower()
    caps = _caps(p, config)
    if op not in ("run", "list", "clear"):
        return _fail(mode, op, f"Unknown op: {op}", state)
    if op == "clear":
        return {"success": True, "mode": mode, "op": "clear", "verdict": "cleared", "rows": [],
                "truncated": False, "_state": _empty_state(), "past_action_summary": "evidence_synth: cleared"}
    if mode not in _MODES:
        return _fail(mode, op, f"Unknown mode: {mode} (want {', '.join(_MODES)})", state)
    if op == "list":
        docs = state.get("docs") or {}
        rows = [{"doc_id": k, "chars": len(str(v.get("text", "")))} for k, v in list(docs.items())[:caps["max_rows"]]]
        return {"success": True, "mode": mode, "op": "list", "verdict": f"docs={len(rows)}",
                "rows": rows, "counts": {"docs": len(rows)}, "truncated": False,
                "past_action_summary": "evidence_synth: listed", "_state": state}
    o = _opts(p, config)
    try:
        if mode in ("locate", "verify"):
            docs = dict(state.get("docs") or {})
            res, err = _RUNNERS[mode](p, o, caps, docs)
            if not err:
                state["docs"] = docs
        elif mode in ("notebook", "matrix"):
            res, err = _RUNNERS[mode](p, o, caps, state)
        else:
            res, err = _RUNNERS[mode](p, o, caps)
    except Exception as e:  # noqa: BLE001 - clean failure, never crash the tab
        res, err = None, str(e)
    if err or res is None:
        return _fail(mode, op, err or "unknown error", state)
    res["mode"], res["op"] = mode, op
    res["past_action_summary"] = f"evidence_synth {mode}: {res.get('verdict', '')}"
    new = dict(state)
    new.update({"has_executed": True, "last_mode": mode, "last_op": op, "last_error": "",
                "truncated": bool(res.get("truncated")),
                "last": {k: v for k, v in res.items() if k != "_state"}})
    if mode == "notebook":
        new["sources"] = res.get("sources", [])
    if mode == "matrix":
        new["questions"] = res.get("questions", [])
    res["_state"] = new
    echo = truncate_text(json.dumps({k: new.get(k) for k in (
        "has_executed", "last_mode", "last_op", "last_error", "truncated")}, ensure_ascii=False), max_chars=600)[0]
    res["doc_state"] = echo
    return res
def generate_evidence_synth_interface(p, tab_label=None):
    state = _load_state(p.get(_STATE_KEY))
    if not state and isinstance(p.get("state_json"), str):
        state = _as_obj(p.get("state_json"))[0]
    last = state.get("last") if isinstance(state.get("last"), dict) else {}
    err = state.get("last_error") or ""
    mode = state.get("last_mode") or "extract"
    result = {"success": not err, "error": err} if state.get("has_executed") else None
    request = [f"  Mode: {mode}  Verdict: {_cap(str(last.get('verdict', '')), 100)}"]
    if state.get("truncated"):
        request.append("  ... (truncated)")
    request.append("")
    def success_lines(_res):
        lines = []
        for row in (last.get("rows") or [])[:10]:
            if not isinstance(row, dict):
                continue
            head = (row.get("text") or row.get("passage") or row.get("representative") or
                    row.get("claim") or row.get("label") or row.get("name") or "")
            tag = row.get("why") or row.get("stance_hint") or row.get("verdict") or row.get("method") or row.get("via") or ""
            lines.append(f"  {_cap(str(head), 80)} — {_cap(str(tag), 40)}")
        nxt = _cap(str(last.get("readiness") or ""), 120)
        if nxt:
            lines.append("  " + nxt)
        return lines
    rendered = build_interface(_APP_ID, tab_label, request, result, success_lines, _EMPTY_HINT)
    return truncate_lines(rendered, max_lines=_INTERFACE_LINES)[0]
class EvidenceSynthHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return generate_evidence_synth_interface(params, tab_label=tab_label)
    def execute(self, params):
        agent_id = params.get("agent_id")
        tab_label = params.get("_tab_label") or params.get("tab_label")
        state = _load_state(params.get(_STATE_KEY))
        if not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        # Tab state is authoritative. The module _STATE map is only a fallback
        # for tab-less calls: a fresh labeled tab must read empty rather than
        # inherit another tab's agent-scoped global state (issue #240).
        if not state and not tab_label:
            state = _STATE.get(str(agent_id or ""), {})
        result = execute_evidence_synth(params, config=_app_config_from(params, self), state=state)
        new_state = result.get("_state", {})
        _STATE[str(agent_id or "")] = dict(new_state)
        if tab_label:
            # Store the authoritative state as a JSON object (not a hand-truncated
            # JSON string). truncate_text appends a plain marker that makes the
            # payload invalid JSON, so the next execute silently reloads {} and
            # loses the source-of-truth tab (issue #240).
            result["_update_tabs"] = [{"app_id": _APP_ID, "tab_label": tab_label,
                                       "params": {_STATE_KEY: new_state, "agent_id": agent_id}}]
        return result
    def get_action_summary(self, params, result):
        return result.get("past_action_summary") or f"evidence_synth: {result.get('mode', 'extract')}"
