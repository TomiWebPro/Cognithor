"""Offline disconfirmation planner for the research loop (tab-state).

Extension-only: imports are limited to AppHandler + apps._lib.*. From capped
leading claims it applies a fixed, documented set of disconfirmation strategies
(no I/O, no network, no execution) and emits challenge queries, a confirmation-
bias flag and ready-to-paste web_search/query_planner params. The last report is
echoed into this app's own tab via _update_tabs under the same _tab_label so it
survives the per-turn context rebuild (tab-authoritative — issue #115; the
module-local _STATE map is a fallback only). Stdlib json/re only; no new helper.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "counterevidence_plan"
_OPS = {"plan", "clear"}
_STRATEGIES = (
    "negate_quantifier", "reverse_relation", "limitation_search",
    "counterexample_search", "retraction_search", "alternative_cause",
    "scope_challenge",
)

_DEFAULT_MIN_CONF = 60
_DEFAULT_MAX_CLAIMS = 15
_DEFAULT_MAX_ROWS = 30
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CLAIMS = 30
_HARD_MAX_ROWS = 60
_HARD_MAX_CHARS = 300

_MAX_LIST_ROWS = 30
_ID_CHARS = 80
_HANDOFF_CHARS = 900
_HANDOFF_CHARS_HARD = 1600
_INTERFACE_LINES = 50

_CONTRA_STANCES = {"contradicts", "against", "refutes", "negative", "opposed", "con", "-1"}
_QUANTIFIERS = {
    "all": "not all", "every": "not every", "always": "not always",
    "never": "at least once", "none": "some", "no": "some",
}
_RELATIONS = {
    "increase": "decrease", "increases": "decreases",
    "improve": "worsen", "improves": "worsens",
    "cause": "does not cause", "causes": "do not cause",
    "reduce": "increase", "reduces": "increases",
    "decrease": "increase", "decreases": "increases",
    "worsen": "improve", "worsens": "improves",
    "raise": "lower", "raises": "lowers",
    "lower": "raise", "lowers": "raises",
}
_TOKEN = re.compile(r"[^a-z0-9]+")
_YEAR = re.compile(r"\b((?:19|20)\d{2})\b")

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"op":"plan","claims":'
    '[{"text":"...","confidence":90,"evidence":[{"stance":"supports"}]}]}.'
)

# Fallback only; tab state (plan_state param / own tab) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _cap_ex(value, max_chars: int):
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, bool(tr)


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_cap(value, default: int, lo: int, hi: int):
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
    return _TOKEN.sub(" ", str(query)).strip().casefold()


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.sub(" ", str(text).casefold()).split() if t]


def _norm_stance(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "against" if value < 0 else "supports"
    s = str(value).strip().casefold()
    return "against" if s in _CONTRA_STANCES else s


def _decode_claims(raw, max_claims: int, max_chars: int):
    """Return (claims, truncated, error)."""
    if raw in (None, "", [], {}):
        return [], False, ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return [], False, "claims must be a valid JSON list"
    if not isinstance(data, list):
        return [], False, "claims must be a JSON list"
    truncated = len(data) > max_claims
    data = data[:max_claims]
    claims: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            return [], False, "each claim must be an object"
        text, ttr = _cap_ex(item.get("text") or item.get("id") or "", max_chars)
        if not text:
            return [], False, "each claim needs a non-empty text or id"
        ident, itr = _cap_ex(item.get("id") or text, _ID_CHARS)
        conf = item.get("confidence")
        try:
            confidence = float(conf) if conf not in (None, "") else None
        except (TypeError, ValueError):
            confidence = None
        evidence = item.get("evidence") or []
        if not isinstance(evidence, list):
            evidence = []
        stances = []
        for ev in evidence:
            stances.append(_norm_stance(ev.get("stance") if isinstance(ev, dict) else ev))
        scope, strn = _cap_ex(item.get("scope") or "", max_chars)
        truncated = truncated or ttr or itr or strn
        claims.append({
            "id": ident or text, "text": text, "confidence": confidence,
            "stances": stances, "scope": scope,
        })
    return claims, truncated, ""


def _decode_list(raw) -> list[str]:
    """Return a capped list of normalized query strings (best-effort)."""
    if raw in (None, "", [], {}):
        return []
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return []
    if isinstance(data, str):
        return [_cap(data, _HARD_MAX_CHARS)]
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if isinstance(item, dict):
            item = item.get("query") or item.get("text") or ""
        q = _cap(item, _HARD_MAX_CHARS)
        if q:
            out.append(q)
    return out[:_HARD_MAX_CLAIMS]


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


def _is_bias_candidate(claim: dict, min_confidence: int) -> bool:
    conf = claim.get("confidence")
    if conf is None or conf < min_confidence:
        return False
    return "against" not in claim.get("stances", [])


def _gen_queries(claim: dict, strategies, goal_tokens, as_of: str, seen: set, max_chars: int):
    """Return (rows, skipped_short) for one claim; mutates the shared seen set."""
    base = _cap(claim["text"], max_chars)
    rows: list[dict] = []
    skipped = 0
    for strat in strategies:
        query = ""
        reason = ""
        if strat == "negate_quantifier":
            m = re.search(r"\b(all|every|always|never|none|no)\b", base, re.I)
            if m:
                repl = _QUANTIFIERS[m.group(1).lower()]
                query = base[:m.start()] + repl + base[m.end():]
                reason = "negated universal quantifier"
        elif strat == "reverse_relation":
            m = re.search(
                r"\b(increases?|improves?|causes?|reduces?|decreases?|worsens?|raises?|lowers?)\b",
                base, re.I,
            )
            if m:
                word = m.group(1).lower()
                repl = _RELATIONS.get(word, word)
                query = base[:m.start()] + repl + base[m.end():]
                reason = "reversed relation direction"
        elif strat in ("limitation_search", "counterexample_search",
                       "retraction_search", "alternative_cause"):
            cue = {
                "limitation_search": "limitations drawbacks failure cases",
                "counterexample_search": "counterexample exception contrary study",
                "retraction_search": "retracted corrected erratum withdrawn",
                "alternative_cause": "alternative explanation confounder",
            }[strat]
            query = base + " " + cue
            reason = "appended " + strat.replace("_", " ") + " cue"
            if goal_tokens and strat in ("limitation_search", "counterexample_search"):
                query += " " + goal_tokens[0]
                reason = "added " + strat.replace("_", " ") + " cue from goal"
        elif strat == "scope_challenge":
            year = _YEAR.search((as_of or "") + " " + (claim.get("scope") or ""))
            if year:
                query = base + " before " + year.group(1)
                reason = "challenged time scope"
            elif claim.get("scope"):
                query = base + " outside " + claim["scope"]
                reason = "challenged population scope"
        if not query:
            continue
        query = _cap(query, max_chars)
        key = _qkey(query)
        if len(key) < 6 or key in seen:
            skipped += 1
            continue
        seen.add(key)
        rows.append({
            "source_claim": claim["id"], "query": query,
            "strategy": strat, "reason": _cap(reason, max_chars),
        })
    return rows, skipped


def _handoff(obj: dict):
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=_HANDOFF_CHARS, marker="",
    )
    if len(text) > _HANDOFF_CHARS_HARD:
        text = text[:_HANDOFF_CHARS_HARD]
        tr = True
    return text, bool(tr)


def _next_actions(report: dict, max_chars: int):
    rows = report["rows"]
    if not rows:
        return "", "", False
    top = rows[0]["query"]
    search, st = _handoff({"app": "web_search", "params": {"query": _cap(top, max_chars)}})
    pending = [{
        "query": r["query"],
        "hints": f"source_claim={r['source_claim']};strategy={r['strategy']}",
    } for r in rows]
    planner, pt = _handoff({
        "app": "query_planner", "op": "add_query",
        "params": {"query": _cap(top, max_chars), "hints": pending[0]["hints"]},
        "more": pending,
    })
    return search, planner, (st or pt)


def _score(claims, strategies, goal, as_of, tried, prior_queries,
           min_confidence, max_rows, max_chars) -> dict:
    goal_tokens = [t for t in _tokens(goal) if len(t) > 2][:3]
    seen: set[str] = set()
    for q in list(tried) + list(prior_queries):
        key = _qkey(q)
        if key:
            seen.add(key)
    rows: list[dict] = []
    challenges: list[str] = []
    unassailable: list[dict] = []
    skipped = 0
    bias_claims: list[str] = []
    for claim in claims:
        if _is_bias_candidate(claim, min_confidence):
            bias_claims.append(claim["id"])
        crows, cskip = _gen_queries(claim, strategies, goal_tokens, as_of, seen, max_chars)
        skipped += cskip
        for row in crows:
            rows.append(row)
            if claim["id"] not in challenges:
                challenges.append(claim["id"])
        if not crows:
            unassailable.append({
                "claim": claim["id"],
                "reason": "no safe disconfirmation angle found",
            })
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    counts = {s: sum(1 for r in rows if r["strategy"] == s) for s in strategies}
    truncated = truncated or len(challenges) > _MAX_LIST_ROWS or len(unassailable) > _MAX_LIST_ROWS
    challenges = challenges[:_MAX_LIST_ROWS]
    unassailable = unassailable[:_MAX_LIST_ROWS]
    search_params, planner_params, htr = _next_actions(
        {"rows": rows}, max_chars,
    )
    return {
        "input_count": len(claims), "rows": rows, "counts": counts,
        "challenges": challenges, "unassailable": unassailable,
        "skipped": skipped, "bias_flag": bool(bias_claims),
        "search_params": search_params, "planner_params": planner_params,
        "truncated": truncated or htr,
    }


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "input_count": 0, "rows": [], "counts": {}, "challenges": [],
        "unassailable": [], "skipped": 0, "bias_flag": False,
        "search_params": "", "planner_params": "", "truncated": False,
    }


def _result(state: dict, op: str, error: str = "") -> dict:
    summary = (
        f"counterevidence_plan: {op} -> claims={state.get('input_count', 0)} "
        f"rows={len(state.get('rows', []))} bias={'yes' if state.get('bias_flag') else 'no'}"
    )
    if error:
        summary = f"counterevidence_plan failed: {error}"
    return {
        "success": not error, "op": op, "error": error or None,
        "input_count": state.get("input_count", 0),
        "rows": state.get("rows", []), "counts": state.get("counts", {}),
        "challenges": state.get("challenges", []),
        "unassailable": state.get("unassailable", []),
        "skipped": state.get("skipped", 0),
        "bias_flag": bool(state.get("bias_flag")),
        "search_params": state.get("search_params", ""),
        "planner_params": state.get("planner_params", ""),
        "truncated": bool(state.get("truncated")),
        "past_action_summary": summary, "_state": state,
    }


def execute_counterevidence_plan(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "plan").strip().lower()

    if op not in _OPS:
        state = dict(state)
        state.update({"has_executed": True, "last_op": op,
                      "last_error": f"Unknown op: {op}"})
        return _result(state, op, f"Unknown op: {op}")
    if op == "clear":
        return _result(_empty_state(), "clear")

    strategies, ok0 = _validate_strategies(params.get("strategies"))
    min_conf, ok1 = _parse_cap(
        params.get("min_confidence", config.get("min_confidence", _DEFAULT_MIN_CONF)),
        _DEFAULT_MIN_CONF, 0, 100,
    )
    max_claims, ok2 = _parse_cap(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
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
        return _result(state, op, "strategies/min_confidence/max_claims/max_rows/max_chars must be valid")

    claims, ctr, err = _decode_claims(params.get("claims"), max_claims, max_chars)
    if err:
        state = dict(state)
        state.update({"has_executed": True, "last_op": op, "last_error": err})
        return _result(state, op, err)
    if not claims:
        state = dict(state)
        state.update({"has_executed": True, "last_op": op,
                      "last_error": "claims must contain at least one claim"})
        return _result(state, op, "claims must contain at least one claim")

    goal, gtr = _cap_ex(params.get("goal") or "", max_chars)
    as_of, atr = _cap_ex(params.get("as_of") or "", max_chars)
    tried = _decode_list(params.get("tried"))
    prior = [r["query"] for r in (state.get("rows") or []) if isinstance(r, dict)]
    report = _score(claims, strategies, goal, as_of, tried, prior,
                    min_conf, max_rows, max_chars)
    report["truncated"] = report["truncated"] or ctr or gtr or atr

    state = dict(state)
    state.update({
        "has_executed": True, "last_op": op, "last_error": "",
        "input_count": report["input_count"], "rows": report["rows"],
        "counts": report["counts"], "challenges": report["challenges"],
        "unassailable": report["unassailable"], "skipped": report["skipped"],
        "bias_flag": report["bias_flag"], "search_params": report["search_params"],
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
        if isinstance(params, dict) and isinstance(params.get("plan_state"), dict):
            return params["plan_state"]
    return {}


def generate_counterevidence_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = _load_state(params.get("plan_state"))
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    result = None
    if has_executed:
        result = {"success": not last_error, "error": last_error}

    rows = state.get("rows") if isinstance(state.get("rows"), list) else []
    request_lines = [
        f"  Claims: {state.get('input_count', 0)}  Challenges: "
        f"{len(state.get('challenges', []))}  Rows: {len(rows)}  "
        f"Bias risk: {'yes' if state.get('bias_flag') else 'no'}",
    ]
    if state.get("skipped"):
        request_lines.append(f"  De-duplicated rewrites suppressed: {state['skipped']}")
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
        handoff = state.get("search_params") or ""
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


class CounterevidencePlanHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_counterevidence_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = _load_state(params.get("plan_state"))
        if not state:
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_counterevidence_plan(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "plan_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"counterevidence_plan: {result.get('op', 'plan')}"
        )
