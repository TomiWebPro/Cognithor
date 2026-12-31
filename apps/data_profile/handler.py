"""Deterministic, read-only row-set data-quality gate for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
From a capped rows_json list of flat {column:value} rows, infer per-column types,
empties, cardinality and numeric ranges; check a nominated join key; emit capped
issues with severities, a clean flag, a suggested key, cleaned rows and a
ready-to-paste data_join.load sketch. Named row-sets live only in this app's own
tab state (echoed via `_update_tabs`, read back through the injected context) -
no new #115 process global. No I/O, no execution, no mutation of other tabs.
"""
from __future__ import annotations

import json
import math
import re
import time
from typing import Optional

from apps._lib.interface import build_interface, tab_result
from apps._lib.output import truncate_text, truncate_lines, finalize_interface
from core.app.app_manager import AppHandler

_DEFAULT_MAX_EMPTY_PCT = 20
_DEFAULT_MAX_ROWS = 100
_HARD_MAX_ROWS = 200
_DEFAULT_MAX_COLS = 20
_HARD_MAX_COLS = 40
_DEFAULT_MAX_VALUES = 30
_HARD_MAX_VALUES = 100
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("load", "profile", "list", "clear")
_INT_RE = re.compile(r"[+-]?\d+")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _clean_cell(value, max_chars: int):
    """Return a JSON-safe, char-capped scalar for tab storage."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return _clean_str(str(value), max_chars)
        return value
    if isinstance(value, str):
        return _clean_str(value, max_chars)
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        text = str(value)
    return _clean_str(text, max_chars)


def _json_line(obj, max_chars: int) -> str:
    """Canonical compact-JSON-then-cap body (issue #158 stand-in).

    Byte-identical to plan_validate and context_audit until gate lands
    apps._lib.output.json_line. Keep this body unchanged.
    """
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _parse_rows(raw, max_rows: int, max_chars: int):
    """Parse rows_json / rows into capped flat dicts. Returns (rows, ok, truncated)."""
    parsed = raw
    if isinstance(raw, str):
        if not raw.strip():
            return [], True, False
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return [], False, False
    if not isinstance(parsed, (list, tuple)):
        return [], False, False
    rows = []
    truncated = len(parsed) > max_rows
    for item in parsed[:max_rows]:
        if not isinstance(item, dict):
            return [], False, truncated
        row = {}
        for key, value in item.items():
            k = _clean_str(key, 64)
            if k and len(row) < 40:
                row[k] = _clean_cell(value, max_chars)
        rows.append(row)
    return rows, True, truncated


from apps._lib.records import columns_of as _columns_of
from apps._lib.records import expand_state_projection as _expand_state_projection
from apps._lib.records import project_state_for_tab as _project_state_for_tab


def _is_empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _classify(value):
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    text = str(value).strip()
    if text.lower() in ("true", "false", "yes", "no"):
        return "boolean"
    if _INT_RE.fullmatch(text):
        return "integer"
    try:
        float(text)
        return "number"
    except (ValueError, TypeError):
        return "string"


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec, max_chars: int) -> dict:
    params = {}
    raw_params = _field(rec, "params")
    if raw_params:
        try:
            params = json.loads(raw_params) or {}
        except (ValueError, TypeError):
            params = {}
    if not isinstance(params, dict):
        params = {}
    return {
        "app_id": _clean_str(_field(rec, "app_id"), 64),
        "tab_label": _clean_str(_field(rec, "tab_label"), 80) or None,
        "params": params,
    }


def _live_tabs(ctx, agent_id: str, max_tabs: int = 40) -> list[dict]:
    """Read the agent's open tabs through the injected context (read-only)."""
    if not agent_id:
        return []
    # Issue #196: the context accessor is authoritative; drop the private
    # _svc/list_open_apps fallbacks that bypassed the tab-state contract.
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=max_tabs) or []
    except Exception:
        rows = []
    return [_normalise_tab(r, 200) for r in rows]


def execute_data_profile(
    *,
    rows_state=None,
    op="profile",
    name="",
    rows_json=None,
    key="",
    max_empty_pct=_DEFAULT_MAX_EMPTY_PCT,
    max_rows=_DEFAULT_MAX_ROWS,
    max_cols=_DEFAULT_MAX_COLS,
    max_values=_DEFAULT_MAX_VALUES,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_rows = _clamp_int(max_rows, _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_cols = _clamp_int(max_cols, _DEFAULT_MAX_COLS, 1, _HARD_MAX_COLS)
    max_values = _clamp_int(max_values, _DEFAULT_MAX_VALUES, 1, _HARD_MAX_VALUES)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op or "profile"
    name = _clean_str(name, 64)
    key = _clean_str(key, 64)
    agent_id = _clean_str(agent_id, 64)
    truncated = False
    try:
        empty_pct_limit = float(max_empty_pct)
    except (TypeError, ValueError):
        empty_pct_limit = float("nan")
    if math.isnan(empty_pct_limit) or empty_pct_limit < 0 or empty_pct_limit > 100:
        empty_pct_limit = _DEFAULT_MAX_EMPTY_PCT
        bad_empty_pct = True
    else:
        bad_empty_pct = False

    state: dict[str, list[dict]] = {}

    def _clean_state_rows(value) -> list[dict]:
        if not isinstance(value, list):
            return []
        cleaned = []
        for row in value[:max_rows]:
            if isinstance(row, dict):
                cleaned.append({
                    _clean_str(k, 64): _clean_cell(v, max_chars)
                    for k, v in row.items() if _clean_str(k, 64)
                })
        return cleaned

    if isinstance(rows_state, (dict, str)):
        seed = rows_state if isinstance(rows_state, dict) else None
        if seed is None and rows_state.strip():
            try:
                seed = json.loads(rows_state)
            except (ValueError, TypeError):
                seed = None
        if isinstance(seed, dict):
            for k, v in seed.items():
                skey = _clean_str(k, 64)
                if skey and isinstance(v, list):
                    state[skey] = _clean_state_rows(v)

    def done(ok, err="", *, rows=None, columns=None, issues=None, key_stats=None,
             suggested="", clean_rows=None, load_params="", row_count=0, clean=True,
             sets=None):
        return {
            "success": ok,
            "op": op,
            "name": name,
            "row_count": row_count,
            "column_count": len(columns or []),
            "columns": columns or [],
            "issues": issues or [],
            "issue_count": len(issues or []),
            "clean": clean,
            "key_stats": key_stats or {},
            "suggested_key": suggested,
            "clean_rows": clean_rows or [],
            "load_params": load_params,
            "sets": sets if sets is not None else _set_summaries(state),
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "rows_state": state,
            "past_action_summary": (
                f"data_profile: {op} rows={row_count} cols={len(columns or [])} "
                f"issues={len(issues or [])} clean={clean} key={suggested or '-'}"
            ) if ok else f"data_profile failed: {err}",
        }

    def _set_summaries(registry: dict) -> list[dict]:
        return [
            {"name": n, "rows": len(r), "columns": _columns_of(r)}
            for n, r in registry.items()
        ]

    if bad_empty_pct:
        return done(False, "max_empty_pct must be a number in [0, 100].")
    if op not in _VALID_OPS:
        return done(False, f"Invalid op: {op!r}. Use load|profile|list|clear.")

    if op == "clear":
        state = {}
        return done(True, sets=[])
    if op == "list":
        return done(True)

    # Determine the rows to profile.
    raw = None
    if rows_json is not None and str(rows_json).strip():
        raw = rows_json
        target_name = name
    elif name and name in state:
        raw = state[name]
        target_name = name
    elif state:
        return done(False, "Supply rows_json or a known 'name'; use op=list to see loaded sets.")
    else:
        return done(False, "No rows to profile: supply rows_json or op=load first.")
    name = target_name

    rows, ok, over = _parse_rows(raw, max_rows, max_chars)
    truncated = truncated or over
    if not ok:
        return done(False, "rows_json must be a JSON list of flat {column:value} objects.")
    if not rows:
        return done(False, "rows_json produced no rows to profile.")

    if op == "load":
        if not name:
            return done(False, "op=load requires a non-empty 'name'.")
        if name not in state and len(state) >= 8:
            # Issue #372: the registry cap is a real bound — evict the oldest.
            state.pop(next(iter(state)))
            truncated = True
        state[name] = rows
        profiled = rows
    else:
        profiled = rows

    deadline = time.monotonic() + timeout_seconds
    all_cols = _columns_of(profiled)
    cols = all_cols[:max_cols]
    if len(all_cols) > max_cols:
        truncated = True

    columns: list[dict] = []
    issues: list[dict] = []
    for col in cols:
        if time.monotonic() > deadline:
            truncated = True
            break
        values = [row.get(col) for row in profiled]
        filled = [v for v in values if not _is_empty(v)]
        empties = len(values) - len(filled)
        empty_pct = round(100 * empties / len(values)) if values else 100
        type_counts: dict[str, int] = {}
        distinct: list[str] = []
        numeric: list[float] = []
        for value in filled:
            kind = _classify(value)
            type_counts[kind] = type_counts.get(kind, 0) + 1
            text = _clean_str(value, max_chars)
            if text not in distinct:
                distinct.append(text)
                if len(distinct) >= max_values:
                    truncated = True
                    break
            if kind in ("integer", "number") and not isinstance(value, bool):
                try:
                    numeric.append(float(value))
                except (ValueError, TypeError):
                    pass
        majority = max(type_counts, key=type_counts.get) if type_counts else "string"
        ranked = sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        mixed = len(ranked) > 1 and ranked[1][1] >= max(1, int(math.ceil(0.1 * len(filled))))
        column_type = "mixed" if mixed else majority
        if mixed:
            issues.append({
                "severity": "warning", "code": "mixed_type", "column": col,
                "detail": ", ".join(f"{k}={v}" for k, v in ranked[:4]),
            })
        if empty_pct >= empty_pct_limit:
            issues.append({
                "severity": "warning", "code": "high_null", "column": col,
                "detail": f"{empty_pct}% empty (>= {empty_pct_limit:g}%)",
            })
        lo = min(numeric) if len(numeric) == len(filled) and numeric else None
        hi = max(numeric) if len(numeric) == len(filled) and numeric else None
        columns.append({
            "name": col,
            "type": column_type,
            "filled": len(filled),
            "empty_pct": empty_pct,
            "distinct": len(distinct),
            "min": lo,
            "max": hi,
            "sample": distinct[0] if distinct else "",
        })

    key_stats: dict = {}
    if key:
        kv = [row.get(key) for row in profiled]
        present_values = [v for v in kv if not _is_empty(v)]
        empties = len(kv) - len(present_values)
        counts: dict[str, int] = {}
        for value in present_values:
            marker = _clean_str(value, max_chars)
            counts[marker] = counts.get(marker, 0) + 1
        duplicates = sum(count - 1 for count in counts.values() if count > 1)
        key_stats = {
            "key": key,
            "present": len(present_values),
            "unique": len(counts),
            "duplicate_rows": duplicates,
            "empty": empties,
        }
        if not present_values:
            issues.append({"severity": "error", "code": "all_empty", "column": key,
                           "detail": f"column '{key}' has no non-empty values"})
        else:
            if empties:
                issues.append({"severity": "error", "code": "empty_key", "column": key,
                               "detail": f"{empties} row(s) have an empty key"})
            if duplicates:
                issues.append({"severity": "error", "code": "duplicate_key", "column": key,
                               "detail": f"{duplicates} duplicate key row(s)"})

    scored = []
    total = max(1, len(profiled))
    for info in columns:
        present_ratio = info["filled"] / total
        unique_ratio = info["distinct"] / total
        scored.append((present_ratio * unique_ratio, info["name"]))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    suggested = scored[0][1] if scored and scored[0][0] > 0 else ""

    clean_rows = profiled
    if key:
        clean_rows = [row for row in profiled if not _is_empty(row.get(key))]
    if len(clean_rows) > max_rows:
        truncated = True
    clean_rows = clean_rows[:max_rows]
    clean = not any(issue["severity"] == "error" for issue in issues)
    # Issue #516: load_params must stay valid JSON — drop trailing rows until
    # the serialized form fits instead of slicing the string mid-object.
    load_rows = list(clean_rows)
    load_cap = max_chars * 12
    while True:
        try:
            raw_load = json.dumps({"op": "load", "name": name, "rows": load_rows},
                                  ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            raw_load = ""
            break
        if len(raw_load) <= load_cap or not load_rows:
            break
        load_rows = load_rows[:-1]
    if len(load_rows) < len(clean_rows):
        truncated = True
    load_params = raw_load if len(raw_load) <= load_cap else _json_line(
        {"op": "load", "name": name, "rows": []}, load_cap)

    return done(
        True,
        columns=columns,
        issues=issues[:max_rows],
        key_stats=key_stats,
        suggested=suggested,
        clean_rows=clean_rows,
        load_params=load_params,
        row_count=len(profiled),
        clean=clean,
    )


def generate_data_profile_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)
    res = result if isinstance(result, dict) else {}
    agent = _clean_str(params.get("agent_id") or res.get("agent_id"), 64)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    if params.get("op") or res.get("op"):
        request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op'), 32)}")
    if params.get("name") or res.get("name"):
        request_lines.append(f"  Name: {_clean_str(params.get('name') or res.get('name'), 64)}")

    def success_lines(r: dict):
        lines = [
            f"  Rows: {r.get('row_count', 0)}  Cols: {r.get('column_count', 0)}  "
            f"Issues: {r.get('issue_count', 0)}  Clean: {'yes' if r.get('clean') else 'no'}  "
            f"Key: {_clean_str(r.get('key_stats', {}).get('key') if isinstance(r.get('key_stats'), dict) else '', 32) or '-'} "
            f"{_clean_str(r.get('suggested_key'), 32)}",
        ]
        for issue in r.get("issues", [])[:10]:
            if not isinstance(issue, dict):
                continue
            # Issue #551: seeded detail is model-controlled — cap display.
            lines.append(f"  {issue.get('severity', '?')} {issue.get('code', '?')} "
                         f"{_clean_str(issue.get('column', '?'), 64)} - {_clean_str(issue.get('detail', ''), 200)}")
        for info in r.get("columns", [])[:10]:
            if not isinstance(info, dict):
                continue
            lines.append(f"    {info.get('name', '?')} | {info.get('type', '?')} | "
                         f"{info.get('empty_pct', 0)}% | distinct={info.get('distinct', 0)}")
        if r.get("load_params"):
            lines.append(f"  Next: {r['load_params']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "data_profile",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"rows_json":"[{\\"id\\":\\"a\\",\\"score\\":<number>},'
        '{\\"id\\":\\"\\",\\"score\\":<number>}]","key":"id"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    out = finalize_interface(out, was_truncated)
    return out


class DataProfileHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_data_profile_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "data_profile") or {}
            except Exception:
                config = {}

        state = params.get("rows_state")
        if not isinstance(state, (dict, str)):
            state = None
            # Issue #302: full registry first (app-owned store), bounded tab
            # projection as the lossy fallback.
            if tab_label and ctx is not None:
                try:
                    store = ctx.app_store(str(agent_id or ""), "data_profile")
                    full = store.get(f"tabrows:{tab_label}") if store is not None else None
                    if isinstance(full, dict) and isinstance(full.get("rows"), dict):
                        state = full["rows"]
                except Exception:
                    pass
            if state is None:
                for tab in _live_tabs(ctx, agent_id):
                    if tab.get("app_id") == "data_profile" and (
                        not tab_label or tab.get("tab_label") == tab_label
                    ):
                        candidate = tab["params"].get("rows_state")
                        if isinstance(candidate, dict):
                            state = _expand_state_projection(candidate)
                            break

        result = execute_data_profile(
            rows_state=state,
            op=params.get("op", "profile") or "profile",
            name=params.get("name", "") or "",
            rows_json=params.get("rows_json"),
            key=params.get("key", "") or "",
            max_empty_pct=params.get("max_empty_pct", config.get("max_empty_pct", _DEFAULT_MAX_EMPTY_PCT)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
            max_cols=params.get("max_cols", config.get("max_cols", _DEFAULT_MAX_COLS)),
            max_values=params.get("max_values", config.get("max_values", _DEFAULT_MAX_VALUES)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "rows_state"
            }
            # Issue #302: the renderer needs counts/issues/columns/load_params
            # only — drop the full cleaned rows from the persisted copy.
            stored.pop("clean_rows", None)
            # Issue #302: persist only the bounded projection in tab params;
            # the full registry goes to the app-owned store (see data_join).
            rows_out = result.get("rows_state", {})
            if ctx is not None:
                try:
                    store = ctx.app_store(str(agent_id or ""), "data_profile")
                    if store is not None:
                        rid = f"tabrows:{tab_label}"
                        store.put(rid, {"rows": rows_out})
                        try:
                            open_labels = {str(r.get("tab_label") or "") for r in
                                           (ctx.list_open_tabs(str(agent_id or "")) or [])
                                           if isinstance(r, dict) and r.get("app_id") == "data_profile"}
                            for other in store.list_ids():
                                if other.startswith("tabrows:") and other != rid:
                                    if other[len("tabrows:"):] not in open_labels:
                                        store.delete(other)
                        except Exception:
                            pass
                except Exception:
                    pass
            result["_update_tabs"] = [{
                "app_id": "data_profile",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "rows_state": _project_state_for_tab(rows_out),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "data_profile ran"
        return f"data_profile failed: {result.get('error', 'unknown error')}"
