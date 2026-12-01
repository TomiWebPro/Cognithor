"""Unified research-loop control app (evidence_synth SPLIT B fold): one offline,
read-only tab-state app folding question_intake/query_planner/fetch_queue/
evidence_sufficiency/evidence_saturation into `mode`
intake|plan|fetch|sufficiency|saturation. One bounded loop registry answers
"what next?" — the stop verdict, the fetch budget and the next query all derive
from the same state via one classifier, so they can never disagree. One
sub-query ledger, one canonical-URL/coverage fetch evaluator, one sufficiency
fold and one diminishing-returns core; no per-mode re-implemented walkers.
Stdlib only; no execution/writes/network; last registry echoes to own tab.
"""
from __future__ import annotations
import json
import math
import re
import unicodedata
from urllib.parse import urlsplit, parse_qsl, urlencode, quote_plus
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "research_loop"
_MODES = ("intake", "plan", "fetch", "sufficiency", "saturation")
_OPS = ("run", "list", "clear")
_STATE_KEY = "loop_state"
_INTERFACE_LINES = 50
_HANDOFF = 900
_STATE_CHARS = 8000
_ID_CAP = 80
_URL_CAP = 400
_TREND_EPS = 0.25
_SUPPORTED = {"supported", "supported_with_caveats"}
_STATUSES = ("pending", "answered", "deadend")
_SCOPE_FIELDS = ("metric", "time", "place", "population", "basis")
_VAGUE = ("best", "good", "great", "fast", "faster", "cheap", "cheaper", "strong",
          "secure", "reliable", "modern", "major", "significant", "leading", "top",
          "popular", "easy")
_REL_TIME = ("recent", "recently", "latest", "currently", "now", "today", "this year", "still", "nowadays")
_PLACE = ("here", "locally", "nearby", "in the area")
_BREADTH = ("all", "every", "any", "everyone", "always", "never")
_DEIXIS = ("it", "they", "this", "that", "these", "those", "the new one", "above", "mentioned")
_EXPLICIT_TIME = re.compile(r"\b(?:19|20)\d{2}\b|\b\d{4}-\d{2}-\d{2}\b|"
                            r"\b(?:last|next|past|previous)\s+\d{1,3}\s*(?:days?|weeks?|months?|years?)\b", re.I)
_MULTI_AND = re.compile(r"\band also\b|\bas well as\b|^and\b", re.I)
_AND_TOKEN = re.compile(r"\band\b", re.I)
_PART_SPLIT = re.compile(r"\?|;|\s+and also\s+|\s+as well as\s+", re.I)
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset("a an and are as at be by do does for from how in is it of on or "
                       "that the this to was what when where which who why will with you your "
                       "about into its not can has have".split())
_TRACKING = frozenset("ref ref_src fbclid gclid gbraid wbraid mc_cid mc_eid igshid "
                      "mkt_tok vero_id oly_enc_id spm scm".split())
_EMPTY_HINT = ('Not executed yet. Run execute with {"mode":"intake",'
               '"question":"What is the best framework and why?"} then '
               '{"mode":"plan","goal":"..."} / {"mode":"fetch",...} / '
               '{"mode":"sufficiency",...} / {"mode":"saturation",...}.')
_STATE: dict[str, dict] = {}

# --------------------------------------------------------------------------- #
# Generic helpers
# --------------------------------------------------------------------------- #
def _cap(v, n):
    if v is None:
        return "", False
    out, tr, _ = truncate_text(" ".join(str(v).split()), max_chars=n, marker="")
    return out, bool(tr)


def _cap1(v, n):
    return _cap(v, n)[0]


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
    if raw is None or raw == "":
        return [], ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return [], "value must be a valid JSON list"
    return (data, "") if isinstance(data, list) else ([], "value must be a JSON list")


def _as_obj(raw):
    if raw is None or raw == "":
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


def _opts(p, config):
    o = _as_obj(p.get("opts_json"))[0]
    if isinstance(config, dict):
        o.update(config)
    return o


def _empty_state():
    return {
        "has_executed": False, "last_mode": "", "last_op": "", "last_error": "", "truncated": False,
        "question": "", "refined_goal": "", "ambiguities": [], "parts": [], "ready": False,
        "goal": "", "queries": [], "next_query": "", "fetch_slots": "", "visited": [], "queue": [],
        "exhausted": None, "subquestions": [], "score": 0.0, "sufficient": None,
        "weakest": None, "gaps": [], "coverage": [], "batches": [], "trend": "", "saturated": None,
        "next_action": "", "handoff": "", "last": {},
    }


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


# --------------------------------------------------------------------------- #
# Shared internals: canonical-URL / coverage fetch evaluator + tokens
# --------------------------------------------------------------------------- #
# #233: local stand-in for gate-owned apps/_lib/text.py::word_tokens
def _tokens(text):
    folded = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return frozenset(t for t in _TOKEN_RE.findall(folded)
                     if len(t) > 1 and t not in _STOPWORDS)


def _canonical_url_core(value, strip, max_chars: int) -> str:
    """Strict canonical-URL core (issue #151 stand-in).

    Byte-identical to evidence_synth's local core until gate lands
    apps._lib.url.canonical_url (issue #151). Per-app policy (strip set + cap)
    stays at the call sites.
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


def _canonical_url(value, strip):
    return _canonical_url_core(value, strip, _URL_CAP)


# --------------------------------------------------------------------------- #
# The single control primitive: one registry -> exactly one next_action
# --------------------------------------------------------------------------- #
def _decide(state):
    """Map the shared loop registry to (action, ready_params). All modes call
    this one classifier, so stop/go/fetch can never disagree."""
    question = _cap1(state.get("refined_goal") or state.get("question") or state.get("goal"), 200)
    if state.get("sufficient") is True:
        return "stop", _handoff({"app": "answer", "op": "init",
                                 "params": {"question": question}})[0]
    if state.get("saturated") is True:
        dry = [r.get("query", "") for r in (state.get("batches") or []) if not r.get("productive")][-3:]
        return "pivot", _handoff({"app": "query_reformer", "params": {"queries": dry},
                                  "reason": "diminishing returns"})[0]
    if state.get("exhausted") is True and state.get("sufficient") is False:
        return "pivot", _handoff({"app": "query_reformer", "params": {"queries": [question]},
                                  "reason": "fetch budget exhausted, evidence insufficient"})[0]
    if state.get("queue"):
        return "fetch", _handoff([{"url": r.get("url", "")} for r in state["queue"]])[0]
    if state.get("fetch_slots"):
        return "fetch", str(state["fetch_slots"])
    nxt = _cap1(state.get("next_query"), 300)
    if nxt:
        return "fetch", _handoff({"app": "web_search", "params": {"query": nxt}})[0]
    if state.get("subquestions") or state.get("queries"):
        return "fetch", _handoff({"app": "web_search", "params": {"query": question}})[0]
    return "stop", _handoff({"app": "answer", "op": "init",
                             "params": {"question": question}})[0]


# --------------------------------------------------------------------------- #
# Mode 1: intake (question_intake) — scope a raw question into the registry
# --------------------------------------------------------------------------- #
def _cue_rows(question, context, max_chars):
    rows, seen = [], set()
    suffix = f" (context: {context})" if context else ""

    def add(cue, kind, field, severity, reason):
        key = (kind, field, cue.casefold())
        if key in seen:
            return
        seen.add(key)
        rows.append({"cue": _cap1(cue, max_chars), "kind": kind, "field": field,
                     "severity": severity, "reason": _cap1(reason + suffix, max_chars)})

    for cue in _VAGUE:
        m = re.search(r"\b" + re.escape(cue) + r"\b", question, re.I)
        if m:
            add(m.group(0), "vague_metric", "metric", "high", "no comparison dimension defined")
    if not _EXPLICIT_TIME.search(question):
        for cue in _REL_TIME:
            m = re.search(r"\b" + re.escape(cue) + r"\b", question, re.I)
            if m:
                add(m.group(0), "missing_scope", "time", "high", "relative time cue with no explicit window")
                break
    for cue, kind, field, reason in (
        (_PLACE, "missing_scope", "place", "place cue with no named location"),
        (_BREADTH, "overbreadth", "population", "universal breadth with no population bound"),
        (_DEIXIS, "ambiguous_reference", "basis", "reference has no antecedent"),
    ):
        for item in cue:
            m = re.search(r"\b" + re.escape(item) + r"\b", question, re.I)
            if m:
                add(m.group(0), kind, field, "medium" if field == "basis" else "high", reason)
                break
    triggers = []
    if question.count("?") > 1:
        triggers.append("multiple '?'")
    if ";" in question:
        triggers.append("';'")
    m = _MULTI_AND.search(question)
    if m:
        triggers.append(m.group(0).strip())
    if len(_AND_TOKEN.findall(question)) >= 2 and not triggers:
        triggers.append("multiple 'and'")
    if triggers:
        add(triggers[0], "multi_part", "", "low", "multiple intents in one question")
    return rows


def _run_intake(p, o, caps, state):
    max_chars, max_rows = caps["max_chars"], caps["max_rows"]
    question, qtr = _cap(p.get("question"), max_chars)
    if not question:
        return None, "question is required for mode=intake"
    context, ctr = _cap(p.get("context", ""), max_chars)
    scope = _as_obj(p.get("assumed_scope"))[0]
    assumed, assumptions = set(), []
    for field in _SCOPE_FIELDS:
        if field in scope:
            value, tr = _cap(scope.get(field), max_chars)
            if value:
                assumed.add(field)
                assumptions.append(f"Assumed {field}: {value}")
    all_rows = _cue_rows(question, context, max_chars)
    open_rows = [r for r in all_rows if not (r.get("field") and r["field"] in assumed)][:max_rows]
    uncovered = sorted({r["field"] for r in open_rows if r.get("field")})
    blocking = [r for r in open_rows if r.get("kind") != "multi_part"]
    goal_bits = [question]
    if assumptions:
        goal_bits.append("Assumptions: " + "; ".join(assumptions))
    goal_bits += [f"[scope TBD: {d}]" for d in uncovered]
    refined, rtr = _cap(" ".join(goal_bits), max_chars)
    segments = [s.strip(" \t\n\r?;") for s in _PART_SPLIT.split(question)]
    parts = []
    for seg in segments:
        text, _ = _cap(seg, max_chars)
        if text:
            parts.append({"id": f"p{len(parts) + 1}", "text": text})
        if len(parts) >= max_rows:
            break
    if not parts:
        parts = [{"id": "p1", "text": question}]
    first = parts[0]["text"]
    handoff, htr = _handoff([{"op": "set_goal", "goal": refined},
                             {"op": "add_query", "query": first}])
    state.update({
        "question": question, "refined_goal": refined, "ambiguities": open_rows, "parts": parts,
        "ready": not blocking, "goal": refined,
        "subquestions": [{"id": pt["id"], "text": pt["text"], "weight": 1.0} for pt in parts],
    })
    trunc = bool(qtr or ctr or rtr or htr or len(all_rows) > max_rows)
    return {
        "rows": open_rows[:max_rows], "counts": {"ambiguities": len(open_rows),
        "parts": len(parts), "uncovered": len(uncovered)}, "handoff": handoff,
        "next_params": handoff, "truncated": trunc,
        "summary": f"intake -> ready={'yes' if not blocking else 'no'} ambiguities={len(open_rows)} parts={len(parts)}",
    }, ""


# --------------------------------------------------------------------------- #
# Mode 2: plan (query_planner) — one sub-query ledger + next query
# --------------------------------------------------------------------------- #
def _norm_q(text):
    return " ".join(str(text).casefold().split())


def _run_plan(p, o, caps, state):
    max_q, max_rows = caps["max_queries"], caps["max_rows"]
    rows = []
    for raw in state.get("queries") or []:
        text, _ = _cap(_row_get(raw, "text"), 200)
        if text:
            rows.append({"text": text, "hints": _cap1(_row_get(raw, "hints"), 200),
                         "status": str(_row_get(raw, "status") or "pending").strip().lower()})
    goal, _ = _cap(p.get("goal", "") or state.get("goal"), 200)
    extra, err2 = _as_list(p.get("queries_json") or "[]")
    if err2:
        return None, f"queries_json {err2}"
    for item in extra:
        if isinstance(item, dict):
            text, _ = _cap(item.get("text"), 200)
            if text and not any(_norm_q(r["text"]) == _norm_q(text) for r in rows):
                rows.append({"text": text, "hints": _cap1(item.get("hints"), 200),
                             "status": "pending"})
    if goal:
        state["goal"] = goal
    if not rows and state.get("subquestions"):
        for sq in state["subquestions"][:max_q]:
            text, _ = _cap(sq.get("text"), 200)
            if text:
                rows.append({"text": text, "hints": "", "status": "pending"})
    rows = rows[-max_q:]
    pending = next((r for r in rows if r["status"] == "pending"), None)
    next_query = " ".join([pending["text"]] + [t.strip() for t in pending["hints"].split(",") if t.strip()]).strip() if pending else ""
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in _STATUSES}
    coverage = " ".join(f"{s}={counts[s]}" for s in _STATUSES) + f" total={len(rows)}"
    # One ready-to-run fetch batch from the ledger: paste next_params straight
    # into fetch.candidates_json — no hand-written JSON, no re-pasted params.
    slots = []
    for i, r in enumerate(rows):
        if r["status"] != "pending":
            continue
        url_hint = next((h.split(":", 1)[1].strip() for h in r["hints"].split(",")
                         if h.strip().lower().startswith("url:")), "")
        url = url_hint or f"https://search.invalid/?q={quote_plus(r['text'])}"
        sqid = next((str(sq.get("id")) for sq in (state.get("subquestions") or [])
                     if _norm_q(sq.get("text")) == _norm_q(r["text"])), "")
        slots.append({"id": f"s{i + 1}", "url": url, "title": r["text"],
                      "subquestion_id": sqid, "score": max(0, 100 - i)})
    slots_json, str_ = _handoff(slots)
    handoff, htr = _handoff({"app": "research_loop", "mode": "fetch",
                             "candidates_json": slots_json,
                             "questions_json": json.dumps(state.get("subquestions") or [])})
    state.update({"queries": rows, "next_query": next_query, "fetch_slots": slots_json})
    return {
        "rows": rows[:max_rows], "counts": dict(counts, total=len(rows)),
        "coverage": coverage, "next_query": next_query, "handoff": handoff,
        "next_params": slots_json,
        "truncated": bool(htr or str_ or len(rows) > max_q),
        "summary": f"plan -> {coverage}, next={next_query or '(none)'}",
    }, ""


# --------------------------------------------------------------------------- #
# Mode 3: fetch (fetch_queue) — canonicalize/dedupe + budgeted batch
# --------------------------------------------------------------------------- #
def _resolve_q(raw, qlist):
    explicit = _cap1(raw.get("subquestion_id") or "", _ID_CAP)
    if explicit:
        return explicit
    if not qlist:
        return ""
    toks = _tokens(str(raw.get("title") or "") + " " + str(raw.get("snippet") or ""))
    best, best_n = "", 0
    for q in qlist:
        n = len(toks & _tokens(q.get("text")))
        if n > best_n or (n == best_n and n > 0 and str(q.get("id")) < best):
            best, best_n = str(q.get("id")), n
    return best if best_n >= 1 else ""


def _run_fetch(p, o, caps, state, config):
    budget, max_rows = caps["max_fetch"], caps["max_rows"]
    strip = set(_TRACKING) | {k.lower() for k in str(o.get("tracking_params", "")).split(",") if k.strip()}
    candidates, err = _as_list(p.get("candidates_json") or "[]")
    if err:
        return None, f"candidates_json {err}"
    if not candidates:
        return None, "candidates_json must not be empty"
    questions, err = _as_list(p.get("subquestions_json") or "[]")
    if err:
        return None, f"subquestions_json {err}"
    if not questions:
        questions = state.get("subquestions") or []
    visited_seed, _ = _as_list(p.get("visited_json") or "[]")
    qlist = [{"id": str(_row_get(q, "id") or f"q{i + 1}"), "text": _cap1(_row_get(q, "text"), 200)}
             for i, q in enumerate(questions) if isinstance(q, dict)]
    strategy = str(o.get("strategy") or "coverage").strip().lower()
    min_score = _float(o.get("min_score", 0), 0, 0, 100)
    registry = list(state.get("visited") or [])
    seen = set(registry)
    for item in visited_seed:
        url = item if isinstance(item, str) else (item.get("url") if isinstance(item, dict) else "")
        canon = _canonical_url(url, strip)
        if canon and canon not in seen and len(registry) < 200:
            registry.append(canon)
            seen.add(canon)
    valid, skipped, local = [], [], set()
    for idx, raw in enumerate(candidates):
        if not isinstance(raw, dict):
            skipped.append({"id": f"c{idx + 1}", "url": "", "reason": "bad_row"})
            continue
        cid = _cap1(raw.get("id") or f"c{idx + 1}", _ID_CAP)
        canon = _canonical_url(raw.get("url"), strip)
        short = _cap1(canon or raw.get("url") or "", _URL_CAP)
        if not canon:
            skipped.append({"id": cid, "url": short, "reason": "bad_url"})
        elif canon in seen:
            skipped.append({"id": cid, "url": short, "reason": "visited"})
        elif canon in local:
            skipped.append({"id": cid, "url": short, "reason": "duplicate"})
        else:
            local.add(canon)
            score = _float(raw.get("score"), 0, 0, 100) if raw.get("score") not in (None, "") else None
            qid = _resolve_q(raw, qlist)
            if score is not None and score < min_score:
                skipped.append({"id": cid, "url": short, "reason": "low_score"})
            elif not qid:
                skipped.append({"id": cid, "url": short, "reason": "no_subquestion"})
            else:
                valid.append({"id": cid, "url": canon, "title": _cap1(raw.get("title"), 200),
                              "score": score, "reason": _cap1(raw.get("reason"), 200),
                              "subquestion_id": qid, "why": "token overlap / explicit"})
    def skey(c):
        return (-(c["score"] if c["score"] is not None else -1), c["id"])
    if strategy == "score":
        selected = sorted(valid, key=skey)[:budget]
    elif strategy == "round_robin":
        groups = {}
        for c in valid:
            groups.setdefault(c.get("query") or "(none)", []).append(c)
        keys = sorted(groups)
        for k in keys:
            groups[k].sort(key=skey)
        selected = []
        while len(selected) < budget:
            progressed = False
            for k in keys:
                if groups[k] and len(selected) < budget:
                    selected.append(groups[k].pop(0))
                    progressed = True
            if not progressed:
                break
    else:
        by_q = {}
        for c in valid:
            by_q.setdefault(c["subquestion_id"], []).append(c)
        for k in by_q:
            by_q[k].sort(key=skey)
        order = [q["id"] for q in qlist] + [k for k in by_q if k not in [q["id"] for q in qlist]]
        selected, used = [], set()
        for qid in order:
            if len(selected) >= budget:
                break
            for c in by_q.get(qid, []):
                if c["id"] not in used:
                    selected.append(c)
                    used.add(c["id"])
                    break
        for c in sorted((x for x in valid if x["id"] not in used), key=skey):
            if len(selected) >= budget:
                break
            selected.append(c)
    queue = [{"id": c["id"], "url": c["url"], "title": c["title"], "score": c["score"],
              "reason": c["reason"], "subquestion_id": c["subquestion_id"], "why": c["why"]}
             for c in selected]
    fetch_params, ftr = _handoff([{"url": r["url"]} for r in queue])
    planned, uncovered = {}, []
    for r in queue:
        planned[r["subquestion_id"]] = planned.get(r["subquestion_id"], 0) + 1
    coverage = []
    for q in qlist:
        is_open = planned.get(q["id"], 0) == 0
        if is_open:
            uncovered.append(q["id"])
        coverage.append({"subquestion_id": q["id"], "text": q["text"],
                         "planned": planned.get(q["id"], 0), "uncovered": is_open})
    handoff, htr = _handoff({"app": "research_loop", "mode": "sufficiency", "params": {
        "claims_json": "[]", "subquestions_json": json.dumps(state.get("subquestions") or [])},
        "note": "assess the fetched evidence for sufficiency"})
    state.update({"visited": registry, "queue": queue, "exhausted": len(queue) == budget,
                  "next_query": "", "batches": state.get("batches") or []})
    trunc = bool(ftr or htr or len(skipped) > max_rows or len(valid) > budget)
    return {
        "rows": queue[:max_rows], "counts": {"planned": len(queue), "skipped": len(skipped),
        "uncovered": len(uncovered), "visited": len(registry)}, "queue": queue[:max_rows],
        "skipped": skipped[:max_rows], "coverage": coverage[:max_rows],
        "exhausted": len(queue) == budget, "fetch_params_json": fetch_params,
        "handoff": handoff, "next_params": fetch_params, "truncated": trunc,
        "summary": f"fetch -> planned={len(queue)} skipped={len(skipped)} exhausted={'yes' if len(queue) == budget else 'no'}",
    }, ""


# --------------------------------------------------------------------------- #
# Mode 4: sufficiency (evidence_sufficiency) — one coverage/score fold
# --------------------------------------------------------------------------- #
def _run_sufficiency(p, o, caps, state):
    max_rows = caps["max_rows"]
    spec, err = _as_list(p.get("subquestions_json") or "[]")
    if err:
        return None, f"subquestions_json {err}"
    if not spec:
        spec = state.get("subquestions") or []
    subqs = []
    for i, raw in enumerate(spec):
        if not isinstance(raw, dict):
            continue
        sid, _ = _cap(_row_get(raw, "id") or f"q{i + 1}", 80)
        text, _ = _cap(_row_get(raw, "text"), 240)
        if sid and text:
            weight = _float(_row_get(raw, "weight", 1), 1, 0.01, 10)
            subqs.append({"id": sid, "text": text, "weight": weight})
    if not subqs:
        return None, "at least one sub-question is required for mode=sufficiency"
    claims, err = _as_list(p.get("claims_json") or "[]")
    if err:
        return None, f"claims_json {err}"
    threshold = _float(o.get("threshold", 0.7), 0.7, 0, 1)
    min_sources = _int(o.get("min_sources", 2), 2, 1, 10)
    require_supported = str(o.get("require_supported", True)).lower() not in ("false", "0", "no")
    agg = {sq["id"]: {"claims": 0, "sources": set(), "supported": 0} for sq in subqs}
    for item in claims:
        if not isinstance(item, dict):
            continue
        sqid = _cap1(item.get("subquestion"), 80)
        if sqid not in agg:
            continue
        verdict = str(item.get("verdict") or "").strip().casefold()
        evidence = item.get("evidence") or []
        if not isinstance(evidence, list):
            return None, "claim evidence must be a list"
        sources = [e.get("source") for e in evidence if isinstance(e, dict) and e.get("source")]
        bucket = agg[sqid]
        bucket["claims"] += 1
        bucket["sources"].update(sources)
        if verdict in _SUPPORTED or not require_supported:
            bucket["supported"] += 1
    coverage = []
    for sq in subqs:
        b = agg[sq["id"]]
        sources_n, supported, claims_n = len(b["sources"]), b["supported"], b["claims"]
        covered = sources_n >= min_sources and supported >= 1
        score = max(0.0, min(1.0, min(1.0, sources_n / min_sources) * (0.5 + 0.5 * supported / max(1, claims_n))))
        if claims_n == 0 and sources_n == 0:
            status, reason = "uncovered", "no claims"
        elif covered:
            status, reason = "covered", f"{sources_n} sources, {supported} supported"
        else:
            status, reason = "weak", "no supported claims" if supported == 0 else f"only {sources_n}/{min_sources} sources"
        coverage.append({"id": sq["id"], "text": sq["text"], "claims": claims_n,
                         "sources": sources_n, "supported": supported, "covered": covered,
                         "status": status, "score": round(score, 4), "reason": _cap1(reason, 240)})
    wsum = sum(sq["weight"] for sq in subqs) or 1.0
    score = max(0.0, min(1.0, sum(r["score"] * subqs[i]["weight"] for i, r in enumerate(coverage)) / wsum))
    counts = {"subquestions": len(coverage),
              "covered": sum(1 for r in coverage if r["status"] == "covered"),
              "weak": sum(1 for r in coverage if r["status"] == "weak"),
              "uncovered": sum(1 for r in coverage if r["status"] == "uncovered"),
              "claims": len(claims)}
    sufficient = score >= threshold and counts["uncovered"] == 0
    weakest = None
    if counts["covered"] < len(coverage):
        row = min(enumerate(coverage), key=lambda pr: (pr[1]["score"], pr[0]))[1]
        weakest = {"id": row["id"], "text": row["text"], "score": row["score"], "reason": row["reason"]}
    handoff, htr = _handoff({"app": "research_loop", "mode": "saturation",
                             "params": {"claims_json": "[]"},
                             "note": "check diminishing returns before the final stop"})
    state.update({"subquestions": subqs, "coverage": coverage, "score": round(score, 4),
                  "sufficient": sufficient, "weakest": weakest, "gaps": [
                      {"subquestion": r["id"], "reason": r["reason"]} for r in coverage if not r["covered"]][:max_rows]})
    weak_text = f"{weakest['id']}: {weakest['text']}" if weakest else ""
    return {
        "rows": coverage[:max_rows], "counts": counts, "score": round(score, 4),
        "sufficient": sufficient, "weakest": weak_text, "coverage": coverage[:max_rows],
        "handoff": handoff, "next_params": handoff, "truncated": bool(htr or len(claims) > 200),
        "summary": f"sufficiency -> score={score:.2f} sufficient={'yes' if sufficient else 'no'} weakest={weakest['id'] if weakest else '-'}",
    }, ""


# --------------------------------------------------------------------------- #
# Mode 5: saturation (evidence_saturation) — one diminishing-returns core
# --------------------------------------------------------------------------- #
def _run_saturation(p, o, caps, state):
    max_rows = caps["max_rows"]
    batches, err = _as_list(p.get("claims_json") or "[]")
    if err:
        return None, f"batches (claims_json) {err}"
    if not batches:
        batches = state.get("batches") or []
    if not batches:
        return None, "no batches to analyze for mode=saturation"
    window = _int(o.get("window", 3), 3, 2, 8)
    min_novel = _int(o.get("min_novel", 1), 1, 0, 10)
    seen_s, seen_c = set(), set()
    rows, novel_total, repeat_total = [], 0, 0
    for idx, batch in enumerate(batches, 1):
        if not isinstance(batch, dict):
            return None, "each batch must be an object"
        query = _cap1(batch.get("query") or batch.get("text"), 240)
        sources = [str(x).strip().casefold() for x in (batch.get("sources") or []) if str(x).strip()]
        claims = [str(x).strip().casefold() for x in (batch.get("claims") or []) if str(x).strip()]
        ns = sum(1 for s in sources if s not in seen_s)
        nc = sum(1 for c in claims if c not in seen_c)
        seen_s.update(sources)
        seen_c.update(claims)
        novel_total += ns + nc
        repeat_total += (len(sources) - ns) + (len(claims) - nc)
        productive = ns >= min_novel or nc >= min_novel
        reason = ("new source(s)" if ns >= min_novel else "new claim(s)") if productive else ("no yield" if ns + nc == 0 else "only repeats")
        rows.append({"index": idx, "query": query, "novel_sources": ns, "novel_claims": nc,
                     "productive": productive, "reason": reason})
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    novel_per = [r["novel_sources"] + r["novel_claims"] for r in rows]
    mid = len(novel_per) // 2
    first = sum(novel_per[:mid]) / len(novel_per[:mid]) if mid else 0.0
    second = sum(novel_per[mid:]) / len(novel_per[mid:]) if novel_per[mid:] else 0.0
    delta = second - first
    trend = "flat" if len(novel_per) < 2 else ("rising" if delta > _TREND_EPS else ("declining" if delta < -_TREND_EPS else "flat"))
    streak = 0
    for r in reversed(rows):
        if r["productive"]:
            break
        streak += 1
    saturated = len(rows) >= window and streak >= window
    handoff, htr = _handoff({"app": "query_reformer" if saturated else "web_search",
                             "params": {"queries": [r["query"] for r in rows if not r["productive"]][-3:]} if saturated
                             else {"query": rows[-1]["query"]},
                             "trend": trend})
    state.update({"batches": rows, "trend": trend, "saturated": saturated})
    return {
        "rows": rows, "counts": {"productive": sum(1 for r in rows if r["productive"]),
        "unproductive": sum(1 for r in rows if not r["productive"]), "novel": novel_total, "repeat": repeat_total},
        "yield_curve": [r["novel_sources"] for r in rows], "novel_total": novel_total,
        "repeat_total": repeat_total, "trend": trend, "saturated": saturated,
        "handoff": handoff, "next_params": handoff, "truncated": bool(truncated or htr),
        "summary": f"saturation -> trend={trend} saturated={'yes' if saturated else 'no'} novel={novel_total}",
    }, ""


_RUNNERS = {
    "intake": lambda p, o, c, s, cfg: _run_intake(p, o, c, s),
    "plan": lambda p, o, c, s, cfg: _run_plan(p, o, c, s),
    "fetch": _run_fetch,
    "sufficiency": lambda p, o, c, s, cfg: _run_sufficiency(p, o, c, s),
    "saturation": lambda p, o, c, s, cfg: _run_saturation(p, o, c, s),
}


def _caps(p, config):
    g = lambda k, d, lo, hi: _int(p.get(k, config.get(k, d)), d, lo, hi)
    rows = g("max_rows", 20, 1, 50)
    return {"max_chars": g("max_chars", 240, 1, 1000), "max_queries": g("max_queries", 10, 1, 30),
            "max_fetch": g("max_fetch", 10, 1, 20), "max_rows": rows}


def _fail(mode, op, err, state, error_state=False):
    if error_state:
        state = _empty_state()
    summary = f"research_loop {mode} failed: {err}"
    return {"success": False, "mode": mode, "op": op, "error": err, "rows": [],
            "counts": {}, "next_action": "stop", "next_params": "", "handoff": "",
            "loop_state": "", "truncated": False, "past_action_summary": summary, "_state": state}


def execute_research_loop(p, config, state):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    for key in ("ambiguities", "parts", "queries", "visited", "queue", "subquestions",
                "coverage", "gaps", "batches"):
        if not isinstance(state.get(key), list):
            state[key] = []
    mode = str(p.get("mode") or "intake").strip().lower()
    op = str(p.get("op") or "run").strip().lower()
    if op not in _OPS:
        return _fail(mode, op, f"Unknown op: {op}", state)
    if mode not in _MODES:
        return _fail(mode, op, f"Unknown mode: {mode} (want {', '.join(_MODES)})", state)
    if op == "clear":
        return {"success": True, "mode": mode, "op": "clear", "rows": [], "counts": {},
                "next_action": "fetch", "next_params": "", "loop_state": "", "truncated": False,
                "_state": _empty_state(), "past_action_summary": "research_loop: cleared"}
    if op == "list" or not state.get("has_executed"):
        if op == "list":
            action, params = _decide(state)
            echo = truncate_text(json.dumps(state, ensure_ascii=False, default=str),
                                 max_chars=1200)[0]
            return {"success": True, "mode": mode, "op": "list", "rows": [], "counts": {},
                    "next_action": action, "next_params": params, "loop_state": echo,
                    "truncated": False, "past_action_summary": "research_loop: listed", "_state": state}
    o, caps = _opts(p, config), _caps(p, config)
    work = dict(state)  # isolate: a failed step leaves the loop registry unchanged
    try:
        res, err = _RUNNERS[mode](p, o, caps, work, config)
    except Exception as exc:  # noqa: BLE001 - clean failure, never crash the tab
        res, err = None, str(exc)
    if err or res is None:
        return _fail(mode, op, err or "unknown error", state)
    state = work
    state.update({"has_executed": True, "last_mode": mode, "last_op": op, "last_error": "",
                  "truncated": bool(res.get("truncated")),
                  "last": {k: v for k, v in res.items() if k != "past_action_summary"}})
    action, params = _decide(state)
    state["next_action"], state["handoff"] = action, res.get("handoff", "")
    res.update({"success": True, "mode": mode, "op": op, "next_action": action, "next_params": params,
                "handoff": res.get("handoff", ""),
                "sufficient": state.get("sufficient"), "saturated": state.get("saturated"),
                "exhausted": state.get("exhausted"), "weakest": str(res.get("weakest") or ""),
                "past_action_summary": f"research_loop {mode}: {res.get('summary', '')}"})
    echo = truncate_text(json.dumps(state, ensure_ascii=False, default=str),
                         max_chars=_STATE_CHARS)[0]
    res["loop_state"] = echo
    res["_state"] = state
    return res


# --------------------------------------------------------------------------- #
# Interface (<= 50 lines per mode via apps/_lib/interface)
# --------------------------------------------------------------------------- #
def generate_research_loop_interface(params, tab_label=None):
    state = _load_state(params.get(_STATE_KEY))
    if not state and isinstance(params.get("state_json"), str):
        state = _as_obj(params.get("state_json"))[0]
    last = state.get("last") if isinstance(state.get("last"), dict) else {}
    err = state.get("last_error") or ""
    mode = str(state.get("last_mode") or params.get("mode") or "intake")
    action, _params = _decide(state) if state else ("fetch", "")
    result = {"success": not err, "error": err} if state.get("has_executed") else None
    request = [f"  Mode: {mode}", f"  Next: {action}"]
    if state.get("sufficient") is not None:
        request.append(f"  Sufficient: {state['sufficient']}  Score: {state.get('score', 0.0):.2f}")
    if state.get("saturated") is not None:
        request.append(f"  Saturated: {state['saturated']}  Trend: {state.get('trend', '')}")
    if state.get("exhausted") is not None:
        request.append(f"  Exhausted: {state['exhausted']}")
    if state.get("truncated"):
        request.append("  ... (truncated)")
    request.append("")

    def success_lines(_res):
        lines = []
        for row in (last.get("rows") or [])[:10]:
            if not isinstance(row, dict):
                continue
            head = (row.get("text") or row.get("title") or row.get("query") or
                    row.get("cue") or row.get("id") or "")
            tag = row.get("reason") or row.get("status") or row.get("kind") or row.get("why") or ""
            lines.append(f"  {_cap1(str(head), 70)} — {_cap1(str(tag), 40)}")
        nxt = _cap1(str(last.get("summary") or ""), 120)
        if nxt:
            lines.append("  " + nxt)
        if last.get("handoff"):
            lines.append("  Handoff: " + _cap1(str(last["handoff"]), 120))
        return lines

    rendered = build_interface(_APP_ID, tab_label, request, result, success_lines, _EMPTY_HINT)
    return truncate_lines(rendered, max_lines=_INTERFACE_LINES)[0]


class ResearchLoopHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return generate_research_loop_interface(params, tab_label=tab_label)

    def execute(self, params):
        agent_id = str(params.get("agent_id") or "")
        tab_label = params.get("_tab_label") or params.get("tab_label")
        state = _load_state(params.get(_STATE_KEY))
        if not state:
            state = _tab_state(getattr(self, "ctx", None), agent_id, str(tab_label or ""))
        # Tab state is authoritative. The module _STATE map is only a fallback
        # for tab-less calls: a fresh labeled tab must read empty rather than
        # inherit another tab's agent-scoped global state (issue #240).
        if not state and not tab_label:
            state = _STATE.get(agent_id, {})
        result = execute_research_loop(params, config=_app_config_from(params, self), state=state)
        new_state = result.get("_state", {})
        _STATE[agent_id] = dict(new_state)
        if tab_label:
            # Tab is authoritative. Do not also pay for the same state in the
            # execute result; tab-less/offline callers still receive loop_state.
            result.pop("loop_state", None)
            # Store the authoritative state as a JSON object (not a hand-truncated
            # JSON string). truncate_text appends a plain marker that makes the
            # payload invalid JSON, so the next execute silently reloads {} and
            # loses the source-of-truth tab (issue #240).
            result["_update_tabs"] = [{"app_id": _APP_ID, "tab_label": tab_label,
                                       "params": {_STATE_KEY: new_state, "agent_id": agent_id}}]
        return result

    def get_action_summary(self, params, result):
        return result.get("past_action_summary") or f"research_loop: {result.get('mode', 'intake')}"
