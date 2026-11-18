"""Deterministic, offline budgeted fetch planner for the research loop.

Extension-only: imports are limited to AppHandler + apps._lib.*. Given a capped
list of ranked source candidates, an optional already-visited URL registry and
optional sub-questions, it canonicalizes URLs, skips visited/duplicate/low-score/
unattributed candidates, allocates a fetch budget across sub-questions by a
declared strategy, and emits an ordered queue with ready-to-paste `fetch_url`
params, skip reasons, per-question coverage and a stop hint when no useful
candidate remains.

State (the visited URL registry + last result) lives in this app's own tab via
_update_tabs (tab-authoritative — issue #115; the module-local _STATE map is a
fallback only); ``state_json`` is an explicit seed/transplant for self-tab
read-back (claim_cluster pattern). No filesystem, network or shell I/O, no code
execution and no writes to another tab: handoffs carry params only, never run
another app (so no fetch_url-style destination guard applies). Stdlib
json/re/urllib.parse only; no new helper needed (reuses interface/output).
"""
from __future__ import annotations

import json
import re
import urllib.parse
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "fetch_queue"
_OPS = {"plan", "record", "list", "clear"}
_STRATEGIES = {"coverage", "score", "round_robin"}

_DEFAULT_BUDGET = 5
_HARD_MAX_BUDGET = 20
_DEFAULT_MIN_SCORE = 0.0
_HARD_MAX_MIN_SCORE = 100.0
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 50
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 500

_INPUT_ROW_CAP = 300          # hard cap on a supplied JSON list before slicing
_MAX_QUESTIONS = 30           # hard cap on sub-questions
_MAX_VISITED = 200            # hard cap on stored canonical URLs
_MAX_STATE_CHARS = 4000       # cap on the emitted state_json registry
_HANDOFF_CHARS = 1400         # cap on each emitted params JSON
_ID_CAP = 80
_URL_CAP = 400
_INTERFACE_LINES = 50
_MIN_TOKEN_OVERLAP = 1

_WS_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for",
    "from", "how", "in", "is", "it", "of", "on", "or", "that", "the", "this",
    "to", "was", "what", "when", "where", "which", "who", "why", "will", "with",
    "you", "your", "about", "into", "its", "not", "can", "has", "have",
}
_TRACKING_PARAMS = {
    "ref", "ref_src", "fbclid", "gclid", "gbraid", "wbraid", "mc_cid",
    "mc_eid", "igshid", "mkt_tok", "vero_id", "oly_enc_id", "spm", "scm",
}

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"candidates_json":['
    '{"id":"c1","url":"https://example.com/a","score":80}],'
    '"questions_json":[{"id":"q1","text":"example topic"}]}.'
)

# Fallback only; tab state (queue_state param / own tab) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _cap_ex(value, max_chars: int):
    text = _WS_RE.sub(" ", str(value if value is not None else "").strip())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, bool(tr)


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_int(value, default: int, lo: int, hi: int):
    if value is None or value == "":
        return default, True
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default, False
    if n < lo or n > hi:
        return default, False
    return n, True


def _parse_score(value, default: float = _DEFAULT_MIN_SCORE):
    if value is None or value == "":
        return default, True
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default, False
    if f != f or f < 0 or f > _HARD_MAX_MIN_SCORE:  # NaN guard
        return default, False
    return f, True


def _as_list(raw):
    """Return (data, error) — accept a native list or a JSON string."""
    if raw in (None, ""):
        return [], ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return [], "value must be a valid JSON list"
    if not isinstance(data, list):
        return [], "value must be a JSON list"
    return data, ""


def _as_obj(raw):
    """Return (data, error) — accept a native dict or a JSON string."""
    if raw in (None, ""):
        return {}, ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return {}, "value must be a valid JSON object"
    if not isinstance(data, dict):
        return {}, "value must be a JSON object"
    return data, ""


def _canonical_url(value) -> str:
    """Lowercase scheme/host, drop fragment + utm_*/tracking params + trailing slash."""
    try:
        parts = urllib.parse.urlsplit(str(value or "").strip())
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            return ""
        host = (parts.hostname or "").lower().rstrip(".")
        if not host:
            return ""
        try:
            port = parts.port
        except ValueError:
            return ""
        path = (parts.path or "").rstrip("/")
        query_pairs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
        ]
        query = urllib.parse.urlencode(query_pairs)
        netloc = host
        if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
            netloc = f"{host}:{port}"
        norm = f"{scheme}://{netloc}{path}"
        out = f"{norm}?{query}" if query else norm
        return out[:_URL_CAP]
    except (ValueError, TypeError):
        return ""


def _coerce_score(value):
    """Return a finite 0-100 float score, or None when absent/invalid."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f or f < 0 or f > _HARD_MAX_MIN_SCORE:
        return None
    return f


def _tokens(text) -> set:
    return {
        t for t in _TOKEN_RE.findall(str(text or "").lower())
        if len(t) > 1 and t not in _STOPWORDS
    }


def _resolve_question(raw: dict, qlist: list[dict], max_chars: int):
    """Return (subquestion_id, why). Empty id means no_subquestion (skip)."""
    explicit = _cap(raw.get("subquestion_id") or "", _ID_CAP)
    if explicit:
        return explicit, "explicit subquestion_id"
    if not qlist:
        return "", ""
    toks = _tokens((raw.get("title") or "") + " " + (raw.get("snippet") or ""))
    if not toks:
        return "", ""
    best, best_n = "", 0
    for q in qlist:
        n = len(toks & q["tokens"])
        if n > best_n or (n == best_n and n > 0 and q["id"] < best):
            best, best_n = q["id"], n
    if best and best_n >= _MIN_TOKEN_OVERLAP:
        return best, f"token overlap ({best_n})"
    return "", ""


def _handoff(obj, max_chars: int = _HANDOFF_CHARS):
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=max_chars, marker="",
    )
    return text, bool(tr)


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "urls": [], "count": 0, "budget": _DEFAULT_BUDGET,
        "strategy": "coverage", "candidate_count": 0, "planned_count": 0,
        "skipped_count": 0, "exhausted": False, "queue": [],
        "fetch_params_json": "", "skipped": [], "coverage": [],
        "uncovered_ids": [], "stop_hint": "", "truncated": False,
    }


def _registry(state: dict):
    urls = (state.get("urls") or [])[:_MAX_VISITED]
    obj = {"urls": urls, "count": len(urls)}
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=_MAX_STATE_CHARS, marker="",
    )
    return text, bool(tr)


def _result(state: dict, op: str, error: str = "") -> dict:
    summary = (
        f"fetch_queue: {op} -> planned={state.get('planned_count', 0)} "
        f"skipped={state.get('skipped_count', 0)} "
        f"uncovered={len(state.get('uncovered_ids') or [])} "
        f"exhausted={'yes' if state.get('exhausted') else 'no'}"
    )
    if error:
        summary = f"fetch_queue failed: {error}"
    state_json, state_tr = _registry(state)
    truncated = bool(state.get("truncated")) or state_tr
    return {
        "success": not error, "op": op, "error": error or None,
        "budget": state.get("budget", _DEFAULT_BUDGET),
        "strategy": state.get("strategy", "coverage"),
        "candidate_count": state.get("candidate_count", 0),
        "planned_count": state.get("planned_count", 0),
        "skipped_count": state.get("skipped_count", 0),
        "exhausted": bool(state.get("exhausted", False)),
        "queue": state.get("queue") or [],
        "fetch_params_json": state.get("fetch_params_json", ""),
        "skipped": state.get("skipped") or [],
        "coverage": state.get("coverage") or [],
        "uncovered_ids": state.get("uncovered_ids") or [],
        "stop_hint": state.get("stop_hint", ""),
        "truncated": truncated,
        "state_json": state_json,
        "past_action_summary": summary, "_state": state,
    }


def _failed(state: dict, op: str, err: str, stop_hint: str = "") -> dict:
    # Clear stale result fields on error so the tab never shows a previous
    # plan's queue as if it were current. The visited registry is retained.
    fresh = _empty_state()
    fresh.update({
        "has_executed": True, "last_op": op, "last_error": err,
        "urls": (state.get("urls") or [])[:_MAX_VISITED],
        "count": len(state.get("urls") or []),
        "stop_hint": stop_hint,
    })
    return _result(fresh, op, err)


def _merge_visited(registry: list, seen: set, rows: list, max_chars: int):
    """Add canonical URLs from strings or {url} rows. Return (truncated)."""
    truncated = False
    for item in rows:
        raw = item if isinstance(item, str) else (
            item.get("url") if isinstance(item, dict) else ""
        )
        canon = _canonical_url(raw)
        if not canon or canon in seen:
            continue
        if len(registry) >= _MAX_VISITED:
            truncated = True
            break
        registry.append(canon)
        seen.add(canon)
    return truncated


def _questions(rows: list, max_chars: int):
    out: list[dict] = []
    for idx, raw in enumerate(rows):
        if not isinstance(raw, dict):
            continue
        qid = _cap(raw.get("id") or f"q{idx + 1}", _ID_CAP) or f"q{idx + 1}"
        text, ttr = _cap_ex(raw.get("text") or "", max_chars)
        weight = _coerce_score(raw.get("weight", 1))
        if weight is None:
            weight = 1.0
        out.append({
            "id": qid, "text": text, "weight": weight,
            "tokens": _tokens(text), "truncated": ttr,
        })
    return out


def _alloc_coverage(valid: list[dict], qlist: list[dict], budget: int) -> list[dict]:
    by_q: dict[str, list[dict]] = {}
    for row in valid:
        by_q.setdefault(row["subquestion_id"], []).append(row)
    for qid in by_q:
        by_q[qid].sort(key=lambda c: (-(c["score"] if c["score"] is not None else -1), c["id"]))

    order = [q["id"] for q in sorted(qlist, key=lambda q: (-q["weight"], q["id"]))]
    for qid in by_q:
        if qid not in order:
            order.append(qid)

    selected: list[dict] = []
    used: set[str] = set()
    for qid in order:
        if len(selected) >= budget:
            break
        for row in by_q.get(qid, []):
            if row["id"] not in used:
                selected.append(row)
                used.add(row["id"])
                break
    rest = sorted(
        (c for c in valid if c["id"] not in used),
        key=lambda c: (-(c["score"] if c["score"] is not None else -1), c["id"]),
    )
    for row in rest:
        if len(selected) >= budget:
            break
        selected.append(row)
        used.add(row["id"])
    return selected


def _alloc_score(valid: list[dict], budget: int) -> list[dict]:
    ordered = sorted(
        valid,
        key=lambda c: (-(c["score"] if c["score"] is not None else -1), c["id"]),
    )
    return ordered[:budget]


def _alloc_round_robin(valid: list[dict], budget: int) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for row in valid:
        groups.setdefault(row["query"] or "(no query)", []).append(row)
    for key in groups:
        groups[key].sort(key=lambda c: (-(c["score"] if c["score"] is not None else -1), c["id"]))
    keys = sorted(groups)
    selected: list[dict] = []
    while len(selected) < budget:
        progressed = False
        for key in keys:
            if groups[key] and len(selected) < budget:
                selected.append(groups[key].pop(0))
                progressed = True
        if not progressed:
            break
    return selected


def _execute_plan(params: dict, config: dict, state: dict, caps: dict,
                  budget: int, strategy: str, min_score: float) -> dict:
    candidates, err = _as_list(params.get("candidates_json") or [])
    if err:
        return _failed(state, "plan", f"candidates_json {err}")
    visited_seed, err = _as_list(params.get("visited_json") or [])
    if err:
        return _failed(state, "plan", f"visited_json {err}")
    questions, err = _as_list(params.get("questions_json") or [])
    if err:
        return _failed(state, "plan", f"questions_json {err}")
    if not candidates:
        hint, _tr = _handoff({
            "app": "evidence_saturation",
            "params": {"op": "record", "candidates": []},
            "note": "no candidates to fetch — assess saturation / stop",
        })
        return _failed(state, "plan", "candidates_json must not be empty", stop_hint=hint)

    max_chars = caps["max_chars"]
    max_rows = caps["max_rows"]
    truncated = False
    if len(candidates) > _INPUT_ROW_CAP:
        candidates, truncated = candidates[:_INPUT_ROW_CAP], True
    if len(questions) > _MAX_QUESTIONS:
        questions, truncated = questions[:_MAX_QUESTIONS], True

    registry = list((state.get("urls") or [])[:_MAX_VISITED])
    seen = set(registry)
    truncated = _merge_visited(registry, seen, visited_seed, max_chars) or truncated

    qlist = _questions(questions, max_chars)
    truncated = truncated or any(q["truncated"] for q in qlist)

    valid: list[dict] = []
    skipped: list[dict] = []
    seen_local: set[str] = set()
    visited_by_q: dict[str, int] = {}

    for idx, raw in enumerate(candidates):
        if not isinstance(raw, dict):
            skipped.append({"id": f"c{idx + 1}", "url": "", "reason": "bad_row"})
            continue
        cid = _cap(raw.get("id") or f"c{idx + 1}", _ID_CAP) or f"c{idx + 1}"
        canon = _canonical_url(raw.get("url"))
        url_short = _cap(canon or raw.get("url") or "", _URL_CAP)
        if not canon:
            skipped.append({"id": cid, "url": url_short, "reason": "bad_url"})
            continue
        if canon in seen:
            skipped.append({"id": cid, "url": url_short, "reason": "visited"})
            qid, _why = _resolve_question(raw, qlist, max_chars)
            if qid:
                visited_by_q[qid] = visited_by_q.get(qid, 0) + 1
            continue
        if canon in seen_local:
            skipped.append({"id": cid, "url": url_short, "reason": "duplicate"})
            continue
        seen_local.add(canon)
        score = _coerce_score(raw.get("score"))
        if score is not None and score < min_score:
            skipped.append({"id": cid, "url": url_short, "reason": "low_score"})
            continue
        qid, why = _resolve_question(raw, qlist, max_chars)
        if not qid:
            skipped.append({"id": cid, "url": url_short, "reason": "no_subquestion"})
            continue
        title, ttr = _cap_ex(raw.get("title") or "", max_chars)
        reason, rtr = _cap_ex(raw.get("reason") or "", max_chars)
        why, wtr = _cap_ex(why, max_chars)
        query, qtr = _cap_ex(raw.get("query") or "", max_chars)
        truncated = truncated or ttr or rtr or wtr or qtr
        valid.append({
            "id": cid, "url": canon, "title": title, "score": score,
            "reason": reason, "query": query, "subquestion_id": qid, "why": why,
        })

    if strategy == "score":
        selected = _alloc_score(valid, budget)
    elif strategy == "round_robin":
        selected = _alloc_round_robin(valid, budget)
    else:
        selected = _alloc_coverage(valid, qlist, budget)

    qtext = {q["id"]: q["text"] for q in qlist}
    queue_rows = [{
        "id": row["id"], "url": row["url"], "title": row["title"],
        "score": row["score"], "reason": row["reason"],
        "subquestion_id": row["subquestion_id"], "why": row["why"],
    } for row in selected]

    fetch_params, fp_tr = _handoff([{"url": row["url"]} for row in queue_rows])
    truncated = truncated or fp_tr

    planned_by_q: dict[str, int] = {}
    for row in queue_rows:
        planned_by_q[row["subquestion_id"]] = planned_by_q.get(row["subquestion_id"], 0) + 1

    coverage: list[dict] = []
    uncovered: list[str] = []
    for q in qlist:
        planned = planned_by_q.get(q["id"], 0)
        visited = visited_by_q.get(q["id"], 0)
        is_uncovered = planned == 0 and visited == 0
        if is_uncovered:
            uncovered.append(q["id"])
        coverage.append({
            "subquestion_id": q["id"], "text": qtext.get(q["id"], ""),
            "planned": planned, "visited": visited, "uncovered": is_uncovered,
        })

    stop_hint = ""
    stop_tr = False
    if not queue_rows:
        stop_hint, stop_tr = _handoff({
            "app": "evidence_saturation",
            "params": {"op": "record", "candidates": []},
            "note": "no useful fetch candidate remains — assess saturation / stop",
        })
    elif uncovered:
        uid = uncovered[0]
        stop_hint, stop_tr = _handoff({
            "app": "query_planner",
            "params": {"action": "add_query", "query": f"sources for {uid} {qtext.get(uid, '')}".strip()},
            "alt": {"app": "evidence_sufficiency", "params": {"op": "assess", "uncovered_ids": uncovered}},
            "note": "uncovered sub-question — find sources or assess the gap before answering",
        })
    truncated = truncated or stop_tr

    new_state = dict(state)
    new_state.update({
        "has_executed": True, "last_op": "plan", "last_error": "",
        "urls": registry, "count": len(registry), "budget": budget,
        "strategy": strategy, "candidate_count": len(candidates),
        "planned_count": len(queue_rows), "skipped_count": len(skipped),
        "exhausted": len(queue_rows) == budget, "queue": queue_rows,
        "fetch_params_json": fetch_params, "skipped": skipped[:max_rows],
        "coverage": coverage[:max_rows], "uncovered_ids": uncovered[:max_rows],
        "stop_hint": stop_hint,
        "truncated": bool(state.get("truncated")) or truncated or len(skipped) > max_rows,
        "max_chars": max_chars,
    })
    return _result(new_state, "plan")


def execute_fetch_queue(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "plan").strip().lower()

    if op not in _OPS:
        return _failed(state, op, f"Unknown op: {op}")
    if op == "clear":
        return _result(_empty_state(), "clear")

    budget, ok1 = _parse_int(
        params.get("budget", config.get("budget", _DEFAULT_BUDGET)),
        _DEFAULT_BUDGET, 1, _HARD_MAX_BUDGET,
    )
    min_score, ok2 = _parse_score(
        params.get("min_score", config.get("min_score", _DEFAULT_MIN_SCORE)),
        _DEFAULT_MIN_SCORE,
    )
    max_rows, ok3 = _parse_int(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars, ok4 = _parse_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    if not (ok1 and ok2 and ok3 and ok4):
        return _failed(
            state, op, "budget/min_score/max_rows/max_chars out of range",
        )
    strategy = str(params.get("strategy", config.get("strategy", "coverage")) or "coverage").strip().lower()
    if strategy not in _STRATEGIES:
        return _failed(state, op, f"bad strategy: {strategy}")
    caps = {"max_rows": max_rows, "max_chars": max_chars}

    # Explicit seed/transplant wins over tab state (claim_cluster pattern).
    if params.get("state_json") not in (None, ""):
        seeded, err = _as_obj(params.get("state_json"))
        if err:
            return _failed(state, op, f"state_json {err}")
        state = seeded

    registry = list((state.get("urls") or [])[:_MAX_VISITED])
    seen = set(registry)

    if op == "list":
        new_state = dict(state)
        new_state.update({"has_executed": True, "last_op": "list", "last_error": ""})
        result = _result(new_state, "list")
        result["urls"] = registry[:max_rows]
        return result

    if op == "record":
        batch, err = _as_list(params.get("batch") or [])
        if err:
            return _failed(state, op, f"batch {err}")
        if not batch:
            return _failed(state, op, "batch must not be empty")
        truncated = _merge_visited(registry, seen, batch, max_chars)
        new_state = dict(state)
        new_state.update({
            "has_executed": True, "last_op": "record", "last_error": "",
            "urls": registry, "count": len(registry), "planned_count": 0,
            "skipped_count": 0, "queue": [], "fetch_params_json": "",
            "skipped": [], "coverage": [], "uncovered_ids": [], "stop_hint": "",
            "exhausted": False,
            "truncated": bool(state.get("truncated")) or truncated,
            "max_chars": max_chars,
        })
        return _result(new_state, "record")

    return _execute_plan(params, config, state, caps, budget, strategy, min_score)


def _row_get(row, key: str, default=None):
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default


def _tab_state(ctx, agent_id, tab_label) -> dict:
    """Read this app's own tab state back through the injected context (read-only)."""
    if not agent_id:
        return {}
    mgr = getattr(ctx, "_agent_app_mgr", None)
    rows = None
    finder = getattr(mgr, "list_open_apps", None)
    if callable(finder):
        try:
            rows = finder(agent_id)
        except Exception:
            rows = None
    if rows is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                rows = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, 40),
                )
            except Exception:
                rows = None
    for row in (rows or []):
        try:
            app_id = str(_row_get(row, "app_id", "") or "")
            label = str(_row_get(row, "tab_label", "") or "")
            raw = _row_get(row, "params", None)
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(params, dict) and isinstance(params.get("queue_state"), dict):
            return params["queue_state"]
    return {}


def generate_fetch_queue_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("queue_state")
    if not isinstance(state, dict):
        state = params.get("state_json")
    if isinstance(state, str) and state.strip():
        state, _err = _as_obj(state)
    if not isinstance(state, dict):
        state = {}
    last_error = state.get("last_error") or ""
    has_executed = bool(state.get("has_executed"))
    result = {"success": not last_error, "error": last_error} if has_executed else None

    request_lines = [
        f"  Budget: {state.get('budget', _DEFAULT_BUDGET)}  "
        f"Planned: {state.get('planned_count', 0)}  "
        f"Skipped: {state.get('skipped_count', 0)}  "
        f"Uncovered: {len(state.get('uncovered_ids') or [])}  "
        f"Exhausted: {'yes' if state.get('exhausted') else 'no'}",
    ]
    if state.get("strategy"):
        request_lines.append(f"  Strategy: {_cap(state.get('strategy'), 40)}")
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(_res: dict):
        lines: list[str] = []
        for row in (state.get("queue") or [])[:12]:
            if not isinstance(row, dict):
                continue
            score = row.get("score")
            score_text = "n/a" if score is None else str(score)
            lines.append(
                f"  {row.get('id', '')} {_cap(row.get('url', ''), 140)} -> "
                f"q{row.get('subquestion_id', '')} "
                f"(score {score_text}; {row.get('why', '')})"
            )
        skipped = state.get("skipped") or []
        if skipped:
            lines.append("  Skip: " + _cap(
                ", ".join(f"{s.get('id', '')}:{s.get('reason', '')}" for s in skipped[:8]),
                260,
            ))
        coverage = state.get("coverage") or []
        if coverage:
            lines.append("  Coverage: " + _cap(
                ", ".join(
                    f"{c.get('subquestion_id', '')}:{c.get('planned', 0)}p/"
                    f"{c.get('visited', 0)}v{'!' if c.get('uncovered') else ''}"
                    for c in coverage[:8]
                ),
                260,
            ))
        uncovered = state.get("uncovered_ids") or []
        if uncovered:
            lines.append("  Uncovered: " + _cap(", ".join(uncovered[:8]), 260))
        hint = state.get("stop_hint") or ""
        if hint:
            lines.append("  Next: " + _cap(hint, 360))
        elif not state.get("queue"):
            lines.append("  No fetches queued yet.")
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )
    out, _tr, _l, _c = truncate_lines(rendered, max_lines=_INTERFACE_LINES)
    return out


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    config = params.get("_app_config")
    if isinstance(config, dict):
        return config
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


class FetchQueueHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_fetch_queue_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("queue_state")
        if not isinstance(state, dict):
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_fetch_queue(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "queue_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"fetch_queue: {result.get('op', 'plan')}"
        )
