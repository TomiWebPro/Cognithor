"""Offline dead-end query reformulation adapter for the research loop (tab-state).

Extension-only: imports are limited to AppHandler + apps._lib.*. From capped
dead-end queries it applies a fixed, documented set of rewrite strategies (no
I/O, no network, no execution) and emits ranked reformulations, strategy counts,
an unrecoverable list and ready-to-paste web_search/query_planner params. The
last report is echoed into this app's own tab via _update_tabs under the same
_tab_label so it survives the per-turn context rebuild (tab-authoritative —
issue #115; the module-local _STATE map is a fallback only). Stdlib json/re only;
no new helper.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "query_reformer"
_OPS = {"reformulate", "clear"}
_STRATEGIES = (
    "site_hint", "add_term", "drop_term", "quote_phrase", "add_year", "synonym",
)

_DEFAULT_MAX_QUERIES = 20
_DEFAULT_MAX_ROWS = 40
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_QUERIES = 40
_HARD_MAX_ROWS = 80
_HARD_MAX_CHARS = 500

_MAX_LIST_ROWS = 30
_HANDOFF_CHARS = 900
_HANDOFF_CHARS_HARD = 1600
_INTERFACE_LINES = 50

_TOKEN = re.compile(r"[^a-z0-9.]+")
_YEAR = re.compile(r"\b((?:19|20)\d{2})\b")
_STOP = {
    "the", "a", "an", "is", "are", "was", "were", "of", "to", "in", "for",
    "and", "or", "with", "on", "at", "by", "how", "does", "do", "did", "what",
    "why", "when", "best", "from", "about", "vs", "v",
}
_BUILTIN_SYNONYMS = {
    "latency": ["response time"], "fast": ["quick"], "slow": ["lagging"],
    "increase": ["grow"], "increases": ["grows"], "error": ["failure"],
    "errors": ["failures"], "api": ["endpoint"], "study": ["research"],
    "users": ["customers"], "price": ["cost"],
}

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"op":"reformulate",'
    '"deadends":[{"query":"...","reason":"no results"}],"goal":"..."}.'
)

# Fallback only; tab state (reform_state param / own tab) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _cap_ex(value, max_chars: int):
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, bool(tr)


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


# #159 stand-in: gate lands apps/_lib/state.py::parse_cap; drop local copy.
def _parse_cap(value, default: int, lo: int, hi: int):
    """Return (value, ok). None/'' = default; bad/out-of-range = (default, False)."""
    if value is None or value == "":
        return default, True
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default, False
    if n < lo or n > hi:
        return default, False
    return n, True


def _qkey(query: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(query)).strip().casefold()


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.sub(" ", str(text).casefold()).split() if t]


def _decode_list(raw, max_chars: int) -> list[str]:
    if raw in (None, "", [], {}):
        return []
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return []
    if isinstance(data, str):
        return [_cap(data, max_chars)]
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if isinstance(item, dict):
            item = item.get("query") or item.get("text") or ""
        q = _cap(item, max_chars)
        if q:
            out.append(q)
    return out


def _decode_deadends(raw, max_queries: int, max_chars: int):
    """Return (deadends, truncated, error)."""
    if raw in (None, "", [], {}):
        return [], False, ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return [], False, "deadends must be a valid JSON list"
    if not isinstance(data, list):
        return [], False, "deadends must be a JSON list"
    truncated = len(data) > max_queries
    data = data[:max_queries]
    out: list[dict] = []
    for item in data:
        if isinstance(item, dict):
            query, qtr = _cap_ex(item.get("query") or "", max_chars)
            reason, rtr = _cap_ex(item.get("reason") or "", max_chars)
            qid, itr = _cap_ex(item.get("query_id") or "", 80)
        else:
            query, qtr = _cap_ex(item, max_chars)
            reason, rtr, qid, itr = "", False, "", False
        if not query:
            return [], False, "each dead-end needs a non-empty query"
        truncated = truncated or qtr or rtr or itr
        out.append({"query": query, "reason": reason, "query_id": qid})
    return out, truncated, ""


def _validate_strategies(raw):
    if raw in (None, "", []):
        return list(_STRATEGIES), True
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return None, False
    if not isinstance(data, list) or not data:
        return None, False
    chosen = []
    for item in data:
        s = str(item).strip()
        if s not in _STRATEGIES:
            return None, False
        if s not in chosen:
            chosen.append(s)
    return [s for s in _STRATEGIES if s in chosen], True


def _validate_synonyms(raw):
    if raw in (None, "", {}, []):
        return dict(_BUILTIN_SYNONYMS), True
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return None, False
    if not isinstance(data, dict):
        return None, False
    table = dict(_BUILTIN_SYNONYMS)
    for key, values in data.items():
        if not isinstance(key, str) or not isinstance(values, list):
            return None, False
        if not all(isinstance(v, str) for v in values):
            return None, False
        table[key.strip().casefold()] = [v.strip() for v in values if v.strip()]
    return table, True


def _find_domain(tokens: list[str]) -> str:
    for tok in tokens:
        if "." in tok and re.search(r"\.[a-z]{2,}", tok):
            return tok
    return ""


def _gen_queries(query: str, strategies, goal_tokens, term_tokens, as_of: str,
                 synonyms: dict, seen: set, max_chars: int, skipped: list):
    """Return (rows, skipped_count) for one dead-end; mutates shared seen/skipped."""
    base = _cap(query, max_chars)
    src_key = _qkey(base)
    qtokens = _tokens(base)
    rows: list[dict] = []
    skipped_count = 0

    def emit(text, strategy, reason):
        nonlocal skipped_count
        text = _cap(text, max_chars)
        key = _qkey(text)
        meaningful = [w for w in _tokens(text) if w not in _STOP and len(w) > 2]
        if not key or key == src_key or len(key) < 5 or not meaningful:
            skipped_count += 1
            return
        if key in seen:
            skipped_count += 1
            skipped.append(text)
            return
        seen.add(key)
        rows.append({
            "source_query": base, "query": text,
            "strategy": strategy, "reason": _cap(reason, max_chars),
        })

    for strat in strategies:
        if strat == "site_hint":
            domain = _find_domain(goal_tokens + term_tokens)
            if domain:
                emit(base + " site:" + domain, strat, "added site: token from goal")
        elif strat == "add_term":
            used = set(qtokens)
            for tok in goal_tokens + term_tokens:
                if len(tok) > 2 and tok not in used:
                    emit(base + " " + tok, strat, f"added term '{tok}'")
                    break
        elif strat == "drop_term":
            for tok in qtokens:
                if tok in _STOP:
                    parts = base.casefold().split(tok, 1)
                    rewritten = (parts[0] + parts[1]).strip() if len(parts) == 2 else base
                    emit(rewritten, strat, f"deleted low-value token '{tok}'")
                    break
        elif strat == "quote_phrase":
            spans = [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(base.casefold()) if m.group(0)]
            words = [w for w in spans if w[0] and w[0] not in _STOP]
            best = None
            for i in range(len(words) - 1):
                if words[i][2] == words[i + 1][1]:
                    score = len(words[i][0]) + len(words[i + 1][0])
                    if best is None or score > best[0]:
                        best = (score, words[i], words[i + 1])
            if best:
                start, end = best[1][1], best[2][2]
                emit(base[:start] + '"' + base[start:end] + '"' + base[end:],
                     strat, f"quoted key phrase '{best[1][0]} {best[2][0]}'")
        elif strat == "add_year":
            year = _YEAR.search(as_of or "")
            if year and not _YEAR.search(base):
                emit(base + " " + year.group(1), strat, "added as-of year")
        elif strat == "synonym":
            for tok in qtokens:
                repl = synonyms.get(tok) or []
                if repl:
                    emit(re.sub(r"\b" + re.escape(tok) + r"\b", repl[0], base, count=1, flags=re.I),
                         strat, f"replaced '{tok}' with '{repl[0]}'")
                    break
    return rows, skipped_count


def _handoff(obj: dict):
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=_HANDOFF_CHARS, marker="",
    )
    if len(text) > _HANDOFF_CHARS_HARD:
        text = text[:_HANDOFF_CHARS_HARD]
        tr = True
    return text, bool(tr)


def _next_actions(rows: list[dict], max_chars: int):
    if not rows:
        return "", "", False
    top = rows[0]["query"]
    search, st = _handoff({"app": "web_search", "params": {"query": _cap(top, max_chars)}})
    pending = [{
        "query": r["query"],
        "hints": f"source_query={r['source_query']};strategy={r['strategy']}",
    } for r in rows]
    planner, pt = _handoff({
        "app": "query_planner", "op": "add_query",
        "params": {"query": _cap(top, max_chars), "hints": pending[0]["hints"]},
        "more": pending,
    })
    return search, planner, (st or pt)


def _score(deadends, strategies, goal, terms, as_of, synonyms, exclude,
           prior_queries, max_rows, max_chars) -> dict:
    goal_tokens = [t for t in _tokens(goal) if len(t) > 2][:6]
    term_tokens = [t for t in _tokens(" ".join(terms)) if len(t) > 2][:6]
    seen: set[str] = set()
    for q in list(exclude) + list(prior_queries):
        key = _qkey(q)
        if key:
            seen.add(key)
    rows: list[dict] = []
    unrecoverable: list[dict] = []
    skipped: list[str] = []
    skipped_count = 0
    for item in deadends:
        before = len(rows)
        crows, cskip = _gen_queries(item["query"], strategies, goal_tokens, term_tokens,
                                    as_of, synonyms, seen, max_chars, skipped)
        skipped_count += cskip
        rows.extend(crows)
        if not crows:
            unrecoverable.append({
                "query": item["query"],
                "reason": item["reason"] or "no safe rewrite found",
            })
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    counts = {s: sum(1 for r in rows if r["strategy"] == s) for s in strategies}
    truncated = truncated or len(unrecoverable) > _MAX_LIST_ROWS or len(skipped) > _MAX_LIST_ROWS
    unrecoverable = unrecoverable[:_MAX_LIST_ROWS]
    skipped = skipped[:_MAX_LIST_ROWS]
    next_query, planner, htr = _next_actions(rows, max_chars)
    return {
        "input_count": len(deadends), "rows": rows, "counts": counts,
        "unrecoverable": unrecoverable, "skipped": skipped,
        "skipped_count": skipped_count, "next_query_params": next_query,
        "planner_params": planner, "truncated": truncated or htr,
    }


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "input_count": 0, "rows": [], "counts": {}, "unrecoverable": [],
        "skipped": [], "skipped_count": 0, "next_query_params": "",
        "planner_params": "", "truncated": False,
    }


def _result(state: dict, op: str, error: str = "") -> dict:
    summary = (
        f"query_reformer: {op} -> deadends={state.get('input_count', 0)} "
        f"rewrites={len(state.get('rows', []))} "
        f"unrecoverable={len(state.get('unrecoverable', []))}"
    )
    if error:
        summary = f"query_reformer failed: {error}"
    return {
        "success": not error, "op": op, "error": error or None,
        "input_count": state.get("input_count", 0),
        "rows": state.get("rows", []), "counts": state.get("counts", {}),
        "unrecoverable": state.get("unrecoverable", []),
        "skipped": state.get("skipped", []),
        "next_query_params": state.get("next_query_params", ""),
        "planner_params": state.get("planner_params", ""),
        "truncated": bool(state.get("truncated")),
        "past_action_summary": summary, "_state": state,
    }


def execute_query_reformer(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "reformulate").strip().lower()

    if op not in _OPS:
        state = dict(state)
        state.update({"has_executed": True, "last_op": op,
                      "last_error": f"Unknown op: {op}"})
        return _result(state, op, f"Unknown op: {op}")
    if op == "clear":
        return _result(_empty_state(), "clear")

    strategies, ok0 = _validate_strategies(params.get("strategies"))
    synonyms, ok1 = _validate_synonyms(params.get("synonyms"))
    max_queries, ok2 = _parse_cap(
        params.get("max_queries", config.get("max_queries", _DEFAULT_MAX_QUERIES)),
        _DEFAULT_MAX_QUERIES, 1, _HARD_MAX_QUERIES,
    )
    max_rows, ok3 = _parse_cap(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars, ok4 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    if not (ok0 and ok1 and ok2 and ok3 and ok4):
        state = dict(state)
        state.update({"has_executed": True, "last_op": op, "last_error": "bad caps"})
        return _result(state, op, "strategies/synonyms/max_queries/max_rows/max_chars must be valid")

    deadends, dtr, err = _decode_deadends(params.get("deadends"), max_queries, max_chars)
    if err:
        state = dict(state)
        state.update({"has_executed": True, "last_op": op, "last_error": err})
        return _result(state, op, err)
    if not deadends:
        state = dict(state)
        state.update({"has_executed": True, "last_op": op,
                      "last_error": "deadends must contain at least one query"})
        return _result(state, op, "deadends must contain at least one query")

    goal, gtr = _cap_ex(params.get("goal") or "", max_chars)
    as_of, atr = _cap_ex(params.get("as_of") or "", max_chars)
    terms = _decode_list(params.get("terms"), max_chars)
    exclude = _decode_list(params.get("exclude"), max_chars)
    prior = [r["query"] for r in (state.get("rows") or []) if isinstance(r, dict)]
    report = _score(deadends, strategies, goal, terms, as_of, synonyms, exclude,
                    prior, max_rows, max_chars)
    report["truncated"] = report["truncated"] or dtr or gtr or atr

    state = dict(state)
    state.update({
        "has_executed": True, "last_op": op, "last_error": "",
        "input_count": report["input_count"], "rows": report["rows"],
        "counts": report["counts"], "unrecoverable": report["unrecoverable"],
        "skipped": report["skipped"], "skipped_count": report["skipped_count"],
        "next_query_params": report["next_query_params"],
        "planner_params": report["planner_params"],
        "truncated": bool(state.get("truncated")) or report["truncated"],
    })
    return _result(state, op)


def _load_state(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                return loaded
        except (ValueError, TypeError):
            pass
    return {}


# #159 stand-in: gate lands apps/_lib/state.py::row_get; drop local copy.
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
        if isinstance(params, dict) and isinstance(params.get("reform_state"), dict):
            return params["reform_state"]
    return {}


def generate_query_reformer_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = _load_state(params.get("reform_state"))
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    result = None
    if has_executed:
        result = {"success": not last_error, "error": last_error}

    rows = state.get("rows") if isinstance(state.get("rows"), list) else []
    skipped = state.get("skipped") if isinstance(state.get("skipped"), list) else []
    unrecoverable = state.get("unrecoverable") if isinstance(state.get("unrecoverable"), list) else []
    request_lines = [
        f"  Deadends: {state.get('input_count', 0)}  Rewrites: {len(rows)}  "
        f"Unrecoverable: {len(unrecoverable)}  Skipped: {len(skipped)}",
    ]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(_res: dict):
        lines: list[str] = []
        for row in rows[:20]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  [{row.get('strategy', '')}] {row.get('query', '')} "
                f"— {row.get('reason', '')}"
            )
        handoff = state.get("next_query_params") or ""
        if handoff:
            lines.append("  Next: " + _cap(handoff, 360))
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


class QueryReformerHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_query_reformer_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = _load_state(params.get("reform_state"))
        if not state:
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_query_reformer(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "reform_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"query_reformer: {result.get('op', 'reformulate')}"
        )
