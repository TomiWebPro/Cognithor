"""Deterministic, offline numeric-claim verifier for the research loop.

Extension-only: imports are limited to AppHandler + apps._lib.*. Given a capped
row-set and a capped list of numeric claims, it recomputes each statistic from
the rows, compares it to the claimed value under an explicit tolerance / check
operator, and emits confirmed / refuted / indeterminate verdicts plus
ready-to-paste handoffs for the existing reconciliation and review apps.

State (stored datasets + last result) lives in this app's own tab via
_update_tabs (tab-authoritative — issue #115; the module-local _STATE map is a
fallback only); ``state_json`` is an explicit seed/transplant for self-tab
read-back (claim_cluster pattern). No filesystem, network or shell I/O, no code
execution and no writes to another tab: handoffs carry params only, never run
another app (so no fetch_url-style destination guard applies). Stdlib
json/re/statistics/math only; no new helper needed (reuses interface/output).
"""
from __future__ import annotations

import json
import math
import re
import statistics
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "metric_recompute"
_OPS = {"verify", "set", "run", "list", "clear"}
_METRICS = {"count", "sum", "mean", "median", "min", "max", "unique_count", "rate"}
_CHECKS = {"eq", "gte", "lte"}
_FILTER_OPS = {"eq", "ne", "gt", "gte", "lt", "lte", "contains"}

_DEFAULT_TOLERANCE = 0.0
_MAX_TOLERANCE = 1e9
_DEFAULT_MAX_ROWS = 60
_HARD_MAX_ROWS = 200
_DEFAULT_MAX_CLAIMS = 20
_HARD_MAX_CLAIMS = 40
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 500

_INPUT_LIST_CAP = 300       # hard cap on a supplied JSON list before slicing
_MAX_DATASETS = 12          # hard cap on stored datasets per agent
_MAX_STATE_CHARS = 4000     # cap on the emitted state_json registry
_HANDOFF_CHARS = 900        # cap on each emitted params JSON
_ID_CAP = 80
_INTERFACE_LINES = 50
_EPS = 1e-9

_WS_RE = re.compile(r"\s+")

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"rows_json":[{"v":2},{"v":8}],'
    '"claims_json":[{"id":"c1","metric":"count","value":2}]}.'
)

# Fallback only; tab state (state_json param / own tab) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _cap_ex(value, max_chars: int):
    text = _WS_RE.sub(" ", str(value if value is not None else "").strip())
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


def _parse_tolerance(value):
    if value is None or value == "":
        return _DEFAULT_TOLERANCE, True
    try:
        t = float(value)
    except (TypeError, ValueError):
        return _DEFAULT_TOLERANCE, False
    if t != t or t < 0 or t > _MAX_TOLERANCE or math.isinf(t):  # NaN/inf guard
        return _DEFAULT_TOLERANCE, False
    return t, True


def _as_list(raw):
    """Return (data, error) — accept a native list or a JSON string."""
    if raw is None or raw == "":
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
    if raw is None or raw == "":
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


def _coerce_float(value):
    """Return a finite float, or None when the value is not numeric."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        f = float(value)
    elif isinstance(value, str):
        try:
            f = float(value.strip())
        except (TypeError, ValueError):
            return None
    else:
        return None
    if f != f or math.isinf(f):
        return None
    return f


def _cell(row, column):
    try:
        return row.get(column)
    except AttributeError:
        return None


def _has_column(rows: list[dict], column: str) -> bool:
    return any(column in row for row in rows)


def _apply_filter(rows: list[dict], column: str, op: str, want):
    """Return filtered rows, or None on a bad filter column."""
    if not column:
        return None
    out: list[dict] = []
    for row in rows:
        cell = _cell(row, column)
        if op == "contains":
            if str(want).casefold() in str(cell if cell is not None else "").casefold():
                out.append(row)
            continue
        a, b = _coerce_float(cell), _coerce_float(want)
        if a is not None and b is not None:
            hit = {"eq": a == b, "ne": a != b, "gt": a > b,
                   "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
        else:
            sa = str(cell if cell is not None else "").casefold()
            sb = str(want if want is not None else "").casefold()
            if op == "eq":
                hit = sa == sb
            elif op == "ne":
                hit = sa != sb
            else:
                hit = False  # ordering needs numbers
        if hit:
            out.append(row)
    return out


def _compute(metric: str, rows: list[dict], column: str):
    """Return (computed, error). computed is a float or None."""
    if metric not in _METRICS:
        return None, f"bad metric: {metric}"
    if metric == "count":
        return float(len(rows)), ""

    if not column:
        return None, "missing column"
    if not _has_column(rows, column):
        return None, f"missing column: {column}"

    if metric == "unique_count":
        seen: set = set()
        for row in rows:
            cell = _cell(row, column)
            f = _coerce_float(cell)
            seen.add(f if f is not None else str(cell).casefold())
        return float(len(seen)), ""

    if metric == "rate":
        hits = 0
        for row in rows:
            cell = _cell(row, column)
            f = _coerce_float(cell)
            if (f is not None and f != 0) or (f is None and bool(cell)):
                hits += 1
        if not rows:
            return None, "empty denominator"
        return hits / len(rows), ""

    # sum / mean / median / min / max need a numeric column value per row.
    values: list[float] = []
    for row in rows:
        f = _coerce_float(_cell(row, column))
        if f is None:
            return None, f"non-numeric value in column: {column}"
        values.append(f)
    if not values:
        return None, f"no values in column: {column}"
    if metric == "sum":
        return float(sum(values)), ""
    if metric == "mean":
        return float(statistics.fmean(values)), ""
    if metric == "median":
        return float(statistics.median(values)), ""
    if metric == "min":
        return float(min(values)), ""
    return float(max(values)), ""


def _compare(computed: float, value: float, tol: float, check: str,
             abs_tol: float, rel_tol: float):
    """Return (verdict, delta, effective_tol, reason)."""
    effective = max(abs_tol, rel_tol * abs(value))
    if abs_tol == 0 and rel_tol == 0 and value == 0:
        effective = _EPS
    delta = round(computed - value, 6)
    if check == "eq":
        ok = abs(computed - value) <= effective
        reason = "within tolerance" if ok else "outside tolerance"
    elif check == "gte":
        ok = computed >= value - effective
        reason = "meets lower bound" if ok else "below lower bound"
    else:  # lte
        ok = computed <= value + effective
        reason = "within upper bound" if ok else "above upper bound"
    return ("confirmed" if ok else "refuted"), delta, round(effective, 9), reason


def _handoff(obj):
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=_HANDOFF_CHARS, marker="",
    )
    return text, bool(tr)


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "datasets": {}, "current": "", "dataset_name": "",
        "row_count": 0, "claim_count": 0, "confirmed": 0, "refuted": 0,
        "indeterminate": 0, "clean": False, "rows": [],
        "discrepancy_ids": [], "indeterminate_ids": [],
        "reconcile_json": "", "verdict_json": "", "review_hint": "",
        "search_hint": "", "truncated": False,
    }


def _registry(state: dict, max_chars: int):
    obj = {
        "datasets": state.get("datasets") or {},
        "current": state.get("current") or "",
    }
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=_MAX_STATE_CHARS, marker="",
    )
    return text, bool(tr)


def _result(state: dict, op: str, error: str = "") -> dict:
    summary = (
        f"metric_recompute: {op} -> claims={state.get('claim_count', 0)} "
        f"ok={state.get('confirmed', 0)} refuted={state.get('refuted', 0)} "
        f"clean={'yes' if state.get('clean') else 'no'}"
    )
    if error:
        summary = f"metric_recompute failed: {error}"
    state_json, state_tr = _registry(state, state.get("max_chars", _DEFAULT_MAX_CHARS))
    truncated = bool(state.get("truncated")) or state_tr
    return {
        "success": not error, "op": op, "error": error or None,
        "dataset_name": state.get("dataset_name", ""),
        "row_count": state.get("row_count", 0),
        "claim_count": state.get("claim_count", 0),
        "confirmed": state.get("confirmed", 0),
        "refuted": state.get("refuted", 0),
        "indeterminate": state.get("indeterminate", 0),
        "clean": bool(state.get("clean", False)),
        "rows": state.get("rows") or [],
        "discrepancy_ids": state.get("discrepancy_ids") or [],
        "indeterminate_ids": state.get("indeterminate_ids") or [],
        "reconcile_json": state.get("reconcile_json", ""),
        "verdict_json": state.get("verdict_json", ""),
        "review_hint": state.get("review_hint", ""),
        "search_hint": state.get("search_hint", ""),
        "truncated": truncated,
        "state_json": state_json,
        "past_action_summary": summary, "_state": state,
    }


def _failed(state: dict, op: str, err: str) -> dict:
    state = dict(state)
    state.update({"has_executed": True, "last_op": op, "last_error": err})
    return _result(state, op, err)


def _score(rows, claims, caps: dict, state: dict, op: str, dataset_name: str) -> dict:
    max_rows = caps["max_rows"]
    max_claims = caps["max_claims"]
    max_chars = caps["max_chars"]
    truncated = False

    if not rows:
        return _failed(state, op, "rows must not be empty")
    if not claims:
        return _failed(state, op, "claims must not be empty")
    if len(rows) > _INPUT_LIST_CAP:
        rows, truncated = rows[:_INPUT_LIST_CAP], True
    if len(claims) > _INPUT_LIST_CAP:
        claims, truncated = claims[:_INPUT_LIST_CAP], True
    if len(rows) > max_rows:
        rows, truncated = rows[:max_rows], True
    if len(claims) > max_claims:
        claims, truncated = claims[:max_claims], True

    clean_rows: list[dict] = []
    for item in rows:
        if not isinstance(item, dict):
            return _failed(state, op, "each row must be an object")
        clean_rows.append(item)

    out_rows: list[dict] = []
    confirmed = refuted = indeterminate = 0
    discrepancy_ids: list[str] = []
    indeterminate_ids: list[str] = []
    computed_map: dict = {}
    verdicts: dict = {}

    for idx, raw in enumerate(claims):
        if not isinstance(raw, dict):
            return _failed(state, op, "each claim must be an object")
        cid, id_tr = _cap_ex(raw.get("id") or f"c{idx + 1}", _ID_CAP)
        cid = cid or f"c{idx + 1}"
        text, ttr = _cap_ex(raw.get("text") or "", max_chars)
        source, strn = _cap_ex(raw.get("source") or "", max_chars)
        metric = str(raw.get("metric") or "").strip().lower()
        column = _cap(raw.get("column") or "", max_chars)
        check = str(raw.get("check") or "eq").strip().lower()
        truncated = truncated or id_tr or ttr or strn

        value = _coerce_float(raw.get("value"))
        abs_tol, tol_ok = _parse_tolerance(raw.get("tolerance", caps["tolerance"]))
        rel_tol, rel_ok = _parse_tolerance(raw.get("relative_tol", 0))
        if value is None:
            indeterminate += 1
            indeterminate_ids.append(cid)
            reason, rtr = _cap_ex("invalid claimed value", max_chars)
            out_rows.append({"id": cid, "text": text, "metric": metric,
                             "computed": None, "claimed": str(raw.get("value") or ""),
                             "delta": None, "check": check, "verdict": "indeterminate",
                             "reason": reason, "source": source})
            verdicts[cid] = {"name": cid, "claim": text,
                             "evidence": [{"text": reason, "source": source or _APP_ID,
                                           "stance": "neutral", "confidence": 0.0}]}
            truncated = truncated or rtr
            continue
        if not tol_ok or not rel_ok:
            indeterminate += 1
            indeterminate_ids.append(cid)
            reason, rtr = _cap_ex("bad tolerance/relative_tol", max_chars)
            out_rows.append({"id": cid, "text": text, "metric": metric,
                             "computed": None, "claimed": value, "delta": None,
                             "check": check, "verdict": "indeterminate",
                             "reason": reason, "source": source})
            verdicts[cid] = {"name": cid, "claim": text,
                             "evidence": [{"text": reason, "source": source or _APP_ID,
                                           "stance": "neutral", "confidence": 0.0}]}
            truncated = truncated or rtr
            continue
        if check not in _CHECKS:
            indeterminate += 1
            indeterminate_ids.append(cid)
            reason, rtr = _cap_ex(f"bad check: {check}", max_chars)
            out_rows.append({"id": cid, "text": text, "metric": metric,
                             "computed": None, "claimed": value, "delta": None,
                             "check": check, "verdict": "indeterminate",
                             "reason": reason, "source": source})
            verdicts[cid] = {"name": cid, "claim": text,
                             "evidence": [{"text": reason, "source": source or _APP_ID,
                                           "stance": "neutral", "confidence": 0.0}]}
            truncated = truncated or rtr
            continue

        scoped = clean_rows
        filter_err = ""
        if "filter" in raw:
            flt = raw.get("filter")
            if not isinstance(flt, dict) or not flt:
                filter_err = "empty filter"
            else:
                fcol = _cap(flt.get("column") or "", max_chars)
                fop = str(flt.get("op") or "eq").strip().lower()
                if fop not in _FILTER_OPS:
                    filter_err = f"bad filter op: {fop}"
                else:
                    scoped = _apply_filter(clean_rows, fcol, fop, flt.get("value"))
                    if scoped is None:
                        filter_err = f"bad filter column: {fcol}"

        if filter_err:
            computed, reason = None, filter_err
            verdict, delta, eff_tol = "indeterminate", None, 0.0
        else:
            computed, reason = _compute(metric, scoped, column)
            if computed is None:
                verdict, delta, eff_tol = "indeterminate", None, 0.0
            else:
                verdict, delta, eff_tol, reason = _compare(
                    computed, value, abs_tol, check, abs_tol, rel_tol,
                )
        reason, rtr = _cap_ex(reason, max_chars)
        truncated = truncated or rtr

        if verdict == "confirmed":
            confirmed += 1
            stance, confidence = "supports", 1.0
        elif verdict == "refuted":
            refuted += 1
            discrepancy_ids.append(cid)
            stance, confidence = "contradicts", 0.0
        else:
            indeterminate += 1
            indeterminate_ids.append(cid)
            stance, confidence = "neutral", 0.0
        if computed is not None:
            computed_map[cid] = round(computed, 6)

        out_rows.append({
            "id": cid, "text": text, "metric": metric,
            "computed": round(computed, 6) if computed is not None else None,
            "claimed": value, "delta": delta, "check": check,
            "verdict": verdict, "reason": reason, "source": source,
        })
        ev_text = _cap(
            f"recomputed {metric}" + (f"[{column}]" if column else "")
            + (f" = {round(computed, 6)}" if computed is not None else "")
            + f" (claimed {value}, delta {delta}) — {reason}",
            max_chars,
        )
        verdicts[cid] = {
            "name": cid, "claim": text,
            "evidence": [{"text": ev_text, "source": source or _APP_ID,
                          "stance": stance, "confidence": confidence}],
        }

    clean = refuted == 0 and indeterminate == 0 and len(out_rows) > 0

    review_hint = ""
    search_hint = ""
    reconcile_json, verdict_json = "", ""
    rtr = vtr = False
    if clean:
        # No correction handoff on a clean run — only a short confirmation.
        review_hint = "All numeric claims recompute to their claimed values."
    else:
        if computed_map:
            reconcile_json, rtr = _handoff({"observations": computed_map})
        if verdicts:
            verdict_json, vtr = _handoff(verdicts)
        if discrepancy_ids:
            review_hint, rhtr = _handoff({
                "op": "review",
                "verdicts": [
                    {"name": row["id"], "text": row["text"], "verdict": "refuted"}
                    for row in out_rows if row["verdict"] == "refuted"
                ],
                "goals": [row["text"] for row in out_rows if row["verdict"] == "refuted"],
            })
            truncated = truncated or rhtr
        if indeterminate_ids:
            target = next(
                (row for row in out_rows if row["verdict"] == "indeterminate"), None,
            )
            if target:
                topic = target.get("text") or target.get("source") or target["id"]
                q = _cap(f"{topic} source data for {target.get('metric', '')}", max_chars)
                search_hint, shtr = _handoff({
                    "app": "web_search", "params": {"query": q},
                    "alt": {"app": "fetch_url", "params": {"url": _cap(
                        target.get("source") or "", max_chars,
                    )}},
                })
                truncated = truncated or shtr
    truncated = truncated or rtr or vtr

    new_state = dict(state)
    new_state.update({
        "has_executed": True, "last_op": op, "last_error": "",
        "dataset_name": dataset_name, "row_count": len(rows),
        "claim_count": len(out_rows), "confirmed": confirmed, "refuted": refuted,
        "indeterminate": indeterminate, "clean": clean, "rows": out_rows,
        "discrepancy_ids": discrepancy_ids, "indeterminate_ids": indeterminate_ids,
        "reconcile_json": reconcile_json, "verdict_json": verdict_json,
        "review_hint": review_hint, "search_hint": search_hint,
        "truncated": bool(state.get("truncated")) or truncated,
        "max_chars": max_chars,
    })
    return _result(new_state, op)


def execute_metric_recompute(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "verify").strip().lower()

    if op not in _OPS:
        return _failed(state, op, f"Unknown op: {op}")
    if op == "clear":
        return _result(_empty_state(), "clear")

    tolerance, ok1 = _parse_tolerance(
        params.get("tolerance", config.get("tolerance", _DEFAULT_TOLERANCE))
    )
    max_rows, ok2 = _parse_cap(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_claims, ok3 = _parse_cap(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
    )
    max_chars, ok4 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    if not (ok1 and ok2 and ok3 and ok4):
        return _failed(
            state, op, "tolerance/max_rows/max_claims/max_chars out of range",
        )
    caps = {
        "tolerance": tolerance, "max_rows": max_rows,
        "max_claims": max_claims, "max_chars": max_chars,
    }

    # Explicit seed/transplant wins over tab state (claim_cluster pattern).
    if params.get("state_json") not in (None, ""):
        seeded, err = _as_obj(params.get("state_json"))
        if err:
            return _failed(state, op, f"state_json {err}")
        state = seeded

    if op == "list":
        new_state = dict(state)
        new_state.update({"has_executed": True, "last_op": "list", "last_error": ""})
        result = _result(new_state, "list")
        datasets = state.get("datasets") or {}
        result["datasets"] = [
            {"name": name, "rows": len((d or {}).get("rows") or []),
             "claims": len((d or {}).get("claims") or [])}
            for name, d in datasets.items() if isinstance(d, dict)
        ]
        return result

    if op == "set":
        raw_ds = params.get("dataset")
        if raw_ds in (None, ""):
            rows, err = _as_list(params.get("rows_json") or [])
            if err:
                return _failed(state, op, f"rows_json {err}")
            claims, err = _as_list(params.get("claims_json") or [])
            if err:
                return _failed(state, op, f"claims_json {err}")
        else:
            ds, err = _as_obj(raw_ds)
            if err:
                return _failed(state, op, f"dataset {err}")
            if "rows" in ds:
                rows, err = _as_list(ds.get("rows") or [])
                if err:
                    return _failed(state, op, f"dataset.rows {err}")
            else:
                rows, err = _as_list(params.get("rows_json") or [])
                if err:
                    return _failed(state, op, f"rows_json {err}")
            if "claims" in ds:
                claims, err = _as_list(ds.get("claims") or [])
                if err:
                    return _failed(state, op, f"dataset.claims {err}")
            else:
                claims, err = _as_list(params.get("claims_json") or [])
                if err:
                    return _failed(state, op, f"claims_json {err}")
        name = _cap(params.get("name") or "current", max_chars) or "current"
        new_state = dict(state)
        datasets = dict(new_state.get("datasets") or {})
        truncated = len(rows) > _INPUT_LIST_CAP or len(claims) > _INPUT_LIST_CAP
        truncated = truncated or (len(datasets) >= _MAX_DATASETS and name not in datasets)
        datasets[name] = {
            "rows": rows[:_INPUT_LIST_CAP], "claims": claims[:_INPUT_LIST_CAP],
        }
        new_state.update({
            "datasets": datasets, "current": name, "dataset_name": name,
            "has_executed": True, "last_op": "set", "last_error": "",
            "truncated": bool(state.get("truncated")) or truncated,
            "max_chars": max_chars,
        })
        return _result(new_state, "set")

    if op == "run":
        name = _cap(params.get("name") or state.get("current") or "", max_chars)
        datasets = state.get("datasets") or {}
        ds = datasets.get(name)
        if not isinstance(ds, dict):
            return _failed(state, op, f"No stored dataset: {name or '(current)'}")
        rows, err = _as_list(ds.get("rows") or [])
        if err:
            return _failed(state, op, f"stored rows {err}")
        claims, err = _as_list(ds.get("claims") or [])
        if err:
            return _failed(state, op, f"stored claims {err}")
        return _score(rows, claims, caps, state, op="run", dataset_name=name)

    # op == verify: score inline supplied data, no state mutation.
    rows, err = _as_list(params.get("rows_json") or [])
    if err:
        return _failed(state, op, f"rows_json {err}")
    claims, err = _as_list(params.get("claims_json") or [])
    if err:
        return _failed(state, op, f"claims_json {err}")
    return _score(rows, claims, caps, state, op="verify", dataset_name="")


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
        if isinstance(params, dict) and isinstance(params.get("recompute_state"), dict):
            return params["recompute_state"]
    return {}


def generate_metric_recompute_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("recompute_state")
    if not isinstance(state, dict):
        state = params.get("state_json")
    if isinstance(state, str) and state.strip():
        state, _err = _as_obj(state)
    if not isinstance(state, dict):
        state = {}
    last_error = state.get("last_error") or ""
    has_executed = bool(state.get("has_executed"))
    result = {"success": not last_error, "error": last_error} if has_executed else None

    counts_line = (
        f"  Rows: {state.get('row_count', 0)}  Claims: {state.get('claim_count', 0)}  "
        f"OK: {state.get('confirmed', 0)}  Refuted: {state.get('refuted', 0)}  "
        f"?: {state.get('indeterminate', 0)}  "
        f"Clean: {'yes' if state.get('clean') else 'no'}"
    )
    request_lines = [counts_line]
    name = state.get("dataset_name") or ""
    if name:
        request_lines.append(f"  Dataset: {_cap(name, 200)}")
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(_res: dict):
        lines: list[str] = []
        for row in (state.get("rows") or [])[:12]:
            if not isinstance(row, dict):
                continue
            computed = row.get("computed")
            ctext = "n/a" if computed is None else str(computed)
            lines.append(
                f"  {row.get('id', '')} {row.get('metric', '')} = {ctext} "
                f"(claimed {row.get('claimed', '')}, delta {row.get('delta', '')}) "
                f"{row.get('verdict', '')} — {row.get('reason', '')}"
            )
        disc = state.get("discrepancy_ids") or []
        if disc:
            lines.append("  Refuted: " + _cap(", ".join(disc[:12]), 200))
        indet = state.get("indeterminate_ids") or []
        if indet:
            lines.append("  Unknown: " + _cap(", ".join(indet[:12]), 200))
        hint = state.get("search_hint") or state.get("review_hint") or ""
        if hint:
            lines.append("  Next: " + _cap(hint, 360))
        elif not state.get("rows"):
            lines.append("  No claims scored yet.")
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


class MetricRecomputeHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_metric_recompute_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("state_json")
        if not isinstance(state, dict):
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_metric_recompute(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "recompute_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"metric_recompute: {result.get('op', 'verify')}"
        )
