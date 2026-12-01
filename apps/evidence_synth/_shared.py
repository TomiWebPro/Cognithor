from __future__ import annotations
from __future__ import annotations
"""Shared internals (split from handler.py, issue #349)."""
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

__all__ = [
    "_APP_ID",
    "_BOILER",
    "_CITATION_RE",
    "_CUE_RE",
    "_EMPTY_HINT",
    "_HANDOFF",
    "_HEDGE",
    "_INTERFACE_LINES",
    "_MAX_SEGMENTS",
    "_MODES",
    "_NEG_RE",
    "_NUMBER_RE",
    "_NUM_RE",
    "_PHRASE_RE",
    "_SENT_RE",
    "_STANCES",
    "_STATE",
    "_STATE_KEY",
    "_STOP",
    "_TOKEN_RE",
    "_TRACKING",
    "_WORD_RE",
    "_app_config_from",
    "_as_list",
    "_as_obj",
    "_canonical_url",
    "_canonical_url_core",
    "_cap",
    "_cap_ex",
    "_caps",
    "_empty_state",
    "_fail",
    "_float",
    "_fold",
    "_fold_chars",
    "_fold_stances",
    "_handoff",
    "_ingest_docs",
    "_int",
    "_load_state",
    "_match",
    "_norm",
    "_opts",
    "_passages",
    "_query_terms",
    "_row_get",
    "_score_passage",
    "_similarity",
    "_snippet",
    "_strip_set",
    "_tab_state",
    "_tokens",
]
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
