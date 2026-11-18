"""Per-agent tab-state research-loop diminishing-returns detector.

Extension-only: imports are limited to AppHandler + apps._lib.*. From a capped
ordered sequence of search/result batches (no I/O, no network) it tracks which
source/claim ids are seen for the first time, computes per-batch novel/repeat
counts, a marginal-yield trend and a saturated flag, and emits a ready-to-paste
stop or pivot handoff. The last report and the recorded batch list are echoed to
this app's own tab via _update_tabs under the same _tab_label so they survive the
per-turn context rebuild (tab-authoritative — issue #115; the module-local _STATE
map is a fallback only). No filesystem, network or shell I/O, no code execution
and no writes to any other tab. Stdlib json/re only; no new helper.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "evidence_saturation"
_OPS = {"record", "analyze", "list", "clear"}

_DEFAULT_MIN_NOVEL = 1
_HARD_MIN_NOVEL = 10
_DEFAULT_WINDOW = 3
_HARD_WINDOW = 8
_DEFAULT_MAX_BATCHES = 20
_HARD_MAX_BATCHES = 30
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 30
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 500

_MAX_IDS = 60
_HANDOFF_CHARS = 900
_INTERFACE_LINES = 50
_TREND_EPS = 0.25
_TOKEN = re.compile(r"[^a-z0-9]+")

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"op":"record","query":"...",'
    '"sources_json":"[\\"a\\",\\"b\\"]"} then {"op":"analyze"}.'
)

# Fallback only; tab state (saturation_state param / own tab) is authoritative.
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


def _norm_ids(raw, max_chars: int):
    """Return (list of normalized ids, was_truncated, error)."""
    if raw is None or raw == "":
        return [], False, ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return [], False, "id list must be valid JSON"
    if not isinstance(data, list):
        return [], False, "id list must be a JSON list"
    out: list[str] = []
    truncated = False
    for item in data:
        ident, tr = _cap_ex(str(item).strip().casefold(), max_chars)
        truncated = truncated or tr
        if ident:
            out.append(ident)
    if len(out) > _MAX_IDS:
        out = out[:_MAX_IDS]
        truncated = True
    return out, truncated, ""


def _decode_batches(raw, max_batches: int, max_chars: int):
    """Return (batches, truncated, error) for an ordered batch list."""
    if raw is None or raw == "" or raw == []:
        return [], False, ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return [], False, "batches_json must be a valid JSON list"
    if not isinstance(data, list):
        return [], False, "batches_json must be a JSON list"
    truncated = False
    if len(data) > max_batches:
        data = data[-max_batches:]
        truncated = True
    batches: list[dict] = []
    for idx, item in enumerate(data, 1):
        if not isinstance(item, dict):
            return [], False, "each batch must be an object"
        query, qtr = _cap_ex(item.get("query") or item.get("text") or "", max_chars)
        truncated = truncated or qtr
        sources, strn, serr = _norm_ids(item.get("sources") or [], max_chars)
        claims, ctr, cerr = _norm_ids(item.get("claims") or [], max_chars)
        if serr or cerr:
            return [], False, serr or cerr
        truncated = truncated or strn or ctr
        batches.append({
            "index": idx, "query": query, "sources": sources, "claims": claims,
        })
    return batches, truncated, ""


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _score(batches: list[dict], min_novel: int, window: int, max_rows: int, max_chars: int) -> dict:
    """Deterministically score an ordered batch list (oldest first)."""
    seen_sources: set[str] = set()
    seen_claims: set[str] = set()
    rows: list[dict] = []
    novel_total = 0
    repeat_total = 0
    for batch in batches:
        sources, claims = batch["sources"], batch["claims"]
        novel_sources = sum(1 for s in sources if s not in seen_sources)
        repeat_sources = len(sources) - novel_sources
        novel_claims = sum(1 for c in claims if c not in seen_claims)
        repeat_claims = len(claims) - novel_claims
        seen_sources.update(sources)
        seen_claims.update(claims)
        novel_total += novel_sources + novel_claims
        repeat_total += repeat_sources + repeat_claims
        productive = novel_sources >= min_novel or novel_claims >= min_novel
        if productive:
            reason = "new source(s)" if novel_sources >= min_novel else "new claim(s)"
        elif novel_sources + novel_claims == 0:
            reason = "no yield"
        else:
            reason = "only repeats"
        rows.append({
            "index": batch["index"], "query": batch["query"],
            "novel_sources": novel_sources, "novel_claims": novel_claims,
            "repeat_sources": repeat_sources, "repeat_claims": repeat_claims,
            "productive": productive, "reason": reason,
        })

    truncated = len(rows) > max_rows
    rows = rows[:max_rows]

    # Trend: mean novel count of first half vs second half.
    novel_per_batch = [r["novel_sources"] + r["novel_claims"] for r in rows]
    mid = len(novel_per_batch) // 2
    first_mean = _mean(novel_per_batch[:mid])
    second_mean = _mean(novel_per_batch[mid:])
    delta = second_mean - first_mean
    if len(novel_per_batch) < 2:
        trend = "flat"
    elif delta > _TREND_EPS:
        trend = "rising"
    elif delta < -_TREND_EPS:
        trend = "declining"
    else:
        trend = "flat"

    # Saturation: the maximal trailing streak of unproductive batches.
    streak = 0
    for row in reversed(rows):
        if row["productive"]:
            break
        streak += 1
    saturated = len(rows) >= window and streak >= window
    first_saturated_batch = rows[len(rows) - streak]["index"] if saturated else None

    counts = {
        "productive": sum(1 for r in rows if r["productive"]),
        "unproductive": sum(1 for r in rows if not r["productive"]),
        "sources": novel_total,
        "claims": repeat_total,
    }

    return {
        "batch_count": len(rows), "rows": rows,
        "yield_curve": [r["novel_sources"] for r in rows],
        "novel_total": novel_total, "repeat_total": repeat_total,
        "trend": trend, "saturated": saturated,
        "first_saturated_batch": first_saturated_batch,
        "counts": counts, "truncated": truncated,
    }


def _handoff(obj: dict):
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=_HANDOFF_CHARS, marker="",
    )
    return text, bool(tr)


def _next_action(report: dict, batches: list[dict], max_chars: int):
    """Return (capped JSON handoff, was_truncated)."""
    if report["saturated"]:
        dry = [r["query"] for r in report["rows"] if not r["productive"]][-3:]
        obj = {
            "app": "evidence_sufficiency", "op": "assess",
            "params": {"claims_json": "[]"},
            "draft": {"app": "answer_seed", "op": "init"},
            "pivot": {"app": "query_reformer", "params": {"queries": dry}},
        }
    elif batches:
        latest = batches[-1]["query"]
        obj = {
            "app": "web_search", "params": {"query": _cap(latest, max_chars)},
            "alt": {"app": "query_planner", "op": "next", "goal": _cap(latest, max_chars)},
        }
    else:
        obj = {
            "app": "web_search", "params": {"query": ""},
            "hint": "No batches recorded — record a search result to measure marginal yield.",
        }
    return _handoff(obj)


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "batches": [], "batch_count": 0, "rows": [], "yield_curve": [],
        "novel_total": 0, "repeat_total": 0, "trend": "flat",
        "saturated": False, "first_saturated_batch": None,
        "counts": {"productive": 0, "unproductive": 0, "sources": 0, "claims": 0},
        "next_action": "", "truncated": False,
    }


def _apply_report(state: dict, report: dict, next_action: str) -> dict:
    state = dict(state)
    state.update({
        "has_executed": True,
        "batch_count": report["batch_count"], "rows": report["rows"],
        "yield_curve": report["yield_curve"], "novel_total": report["novel_total"],
        "repeat_total": report["repeat_total"], "trend": report["trend"],
        "saturated": report["saturated"],
        "first_saturated_batch": report["first_saturated_batch"],
        "counts": report["counts"], "next_action": next_action,
        "truncated": state.get("truncated", False) or report["truncated"],
    })
    return state


def _result(state: dict, op: str, error: str = "") -> dict:
    summary = (
        f"evidence_saturation: {op} -> batches={state.get('batch_count', 0)} "
        f"novel={state.get('novel_total', 0)} trend={state.get('trend', 'flat')} "
        f"saturated={'yes' if state.get('saturated') else 'no'}"
    )
    if error:
        summary = f"evidence_saturation failed: {error}"
    return {
        "success": not error, "op": op, "error": error or None,
        "batch_count": state.get("batch_count", 0), "rows": state.get("rows", []),
        "yield_curve": state.get("yield_curve", []),
        "novel_total": state.get("novel_total", 0),
        "repeat_total": state.get("repeat_total", 0),
        "trend": state.get("trend", "flat"),
        "saturated": bool(state.get("saturated")),
        "first_saturated_batch": state.get("first_saturated_batch"),
        "counts": state.get("counts", {}),
        "next_action": state.get("next_action", ""),
        "truncated": bool(state.get("truncated")),
        "past_action_summary": summary, "_state": state,
    }


def execute_evidence_saturation(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "analyze").strip().lower()

    if op not in _OPS:
        state = dict(state)
        state.update({"has_executed": True, "last_op": op,
                      "last_error": f"Unknown op: {op}"})
        return _result(state, op, f"Unknown op: {op}")
    if op == "clear":
        return _result(_empty_state(), "clear")

    min_novel, ok1 = _parse_cap(
        params.get("min_novel", config.get("min_novel", _DEFAULT_MIN_NOVEL)),
        _DEFAULT_MIN_NOVEL, 0, _HARD_MIN_NOVEL,
    )
    window, ok2 = _parse_cap(
        params.get("window", config.get("window", _DEFAULT_WINDOW)),
        _DEFAULT_WINDOW, 2, _HARD_WINDOW,
    )
    max_batches, ok3 = _parse_cap(
        params.get("max_batches", config.get("max_batches", _DEFAULT_MAX_BATCHES)),
        _DEFAULT_MAX_BATCHES, 1, _HARD_MAX_BATCHES,
    )
    max_rows, ok4 = _parse_cap(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars, ok5 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    if not (ok1 and ok2 and ok3 and ok4 and ok5):
        state = dict(state)
        state.update({"has_executed": True, "last_op": op, "last_error": "bad caps"})
        return _result(state, op, "min_novel/window/max_batches/max_rows/max_chars must be integers in range")

    if op == "record":
        query, qtr = _cap_ex(params.get("query") or "", max_chars)
        if not query:
            state = dict(state)
            state.update({"has_executed": True, "last_op": op,
                          "last_error": "query is required for op=record"})
            return _result(state, op, "query is required for op=record")
        sources, strn, serr = _norm_ids(params.get("sources_json") or [], max_chars)
        claims, ctr, cerr = _norm_ids(params.get("claims_json") or [], max_chars)
        if serr or cerr:
            state = dict(state)
            state.update({"has_executed": True, "last_op": op,
                          "last_error": serr or cerr})
            return _result(state, op, serr or cerr)
        batches = list(state.get("batches") or [])
        batches.append({
            "index": len(batches) + 1, "query": query,
            "sources": sources, "claims": claims,
        })
        if len(batches) > max_batches:
            batches = batches[-max_batches:]
            for i, batch in enumerate(batches, 1):
                batch["index"] = i
        state = dict(state)
        state["batches"] = batches
        state["truncated"] = bool(state.get("truncated")) or qtr or strn or ctr or len(batches) == max_batches
    elif op == "analyze":
        raw = params.get("batches_json")
        if raw not in (None, "", [], {}):
            batches, tr, err = _decode_batches(raw, max_batches, max_chars)
            if err:
                state = dict(state)
                state.update({"has_executed": True, "last_op": op, "last_error": err})
                return _result(state, op, err)
            state = dict(state)
            state["truncated"] = bool(state.get("truncated")) or tr
        else:
            batches = list(state.get("batches") or [])
            if len(batches) > max_batches:
                batches = batches[-max_batches:]
                state = dict(state)
                state["truncated"] = True
    else:  # list
        state = dict(state)
        state["has_executed"] = True
        state["last_op"] = "list"
        return _result(state, "list")

    report = _score(batches, min_novel, window, max_rows, max_chars)
    next_action, ntr = _next_action(report, batches, max_chars)
    state["truncated"] = bool(state.get("truncated")) or report["truncated"] or ntr
    state["last_op"] = op
    state["last_error"] = ""
    state = _apply_report(state, report, next_action)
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
        if isinstance(params, dict) and isinstance(params.get("saturation_state"), dict):
            return params["saturation_state"]
    return {}


def generate_saturation_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = _load_state(params.get("saturation_state"))
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    result = None
    if has_executed:
        result = {"success": not last_error, "error": last_error}

    rows = state.get("rows") if isinstance(state.get("rows"), list) else []
    request_lines = [
        f"  Batches: {state.get('batch_count', 0)}  Novel: {state.get('novel_total', 0)}  "
        f"Repeat: {state.get('repeat_total', 0)}  Trend: {state.get('trend', 'flat')}  "
        f"Saturated: {'yes' if state.get('saturated') else 'no'}",
    ]
    if state.get("first_saturated_batch"):
        request_lines.append(f"  Saturated from batch #{state['first_saturated_batch']}")
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(_res: dict):
        lines: list[str] = []
        for row in rows[:20]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  {row.get('index', '')}. {row.get('query', '')} "
                f"novel={row.get('novel_sources', 0)}/{row.get('novel_claims', 0)} "
                f"repeat={row.get('repeat_sources', 0)}/{row.get('repeat_claims', 0)} "
                f"{'productive' if row.get('productive') else 'dry'} — {row.get('reason', '')}"
            )
        handoff = state.get("next_action") or ""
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


class EvidenceSaturationHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_saturation_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = _load_state(params.get("saturation_state"))
        if not state:
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_evidence_saturation(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "saturation_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"evidence_saturation: {result.get('op', 'analyze')}"
        )
