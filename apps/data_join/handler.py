"""Deterministic composition over named row-sets held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. Row-sets are
supplied explicitly via `rows` (the offline/simulator path). No filesystem/
network I/O and no code execution: the labeled tab row is the single source of
truth (issue #115). State is echoed into this tab's params after every op and
read back through the injected context's authoritative ``list_open_tabs``
accessor, so clearing the process (or restarting it) cannot silently reset a
labeled tab. The module ledger is only a cache for tab-less/offline calls.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface, tab_result
from apps._lib.output import truncate_text, truncate_lines, mark_truncated, finalize_interface
from core.app.app_manager import AppHandler

_DEFAULT_MAX_SETS = 8
_HARD_MAX_SETS = 20
_DEFAULT_MAX_ROWS = 50
_HARD_MAX_ROWS = 200
_DEFAULT_MAX_CHARS = 4000
_HARD_MAX_CHARS = 8000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_MAX_COLS = 20
_CELL_CHARS = 120
_INTERFACE_LINES = 50
_VALID_OPS = ("load", "join", "union", "intersect", "dedupe", "list", "clear")
_VALUES = (str, int, float, bool)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_APP_ID = "data_join"

# Bounded cache for tab-less/offline calls only (issue #115). A labeled tab's
# persisted params are authoritative and are read through ctx.list_open_tabs.
_LEDGERS: dict[tuple[str, str], dict] = {}
_MAX_LEDGERS = 64


def _ledger_key(agent_id: str, tab_label: str) -> tuple[str, str]:
    return (str(agent_id or ""), str(tab_label or ""))


def _ledger_get(key: tuple[str, str]) -> dict:
    ledger = _LEDGERS.get(key, {})
    return ledger if isinstance(ledger, dict) else {}


def _ledger_set(key: tuple[str, str], state: dict) -> None:
    if key not in _LEDGERS and len(_LEDGERS) >= _MAX_LEDGERS:
        for oldest in list(_LEDGERS)[: max(1, _MAX_LEDGERS // 4)]:
            _LEDGERS.pop(oldest, None)
    _LEDGERS[key] = state


def _tab_sets_state(ctx, agent_id: str, tab_label: str) -> dict:
    """Read this app's authoritative state from its own persisted tab (issue #115).

    Uses the context's agent-scoped ``list_open_tabs`` accessor — the same
    controlled read path every app uses — so no private service handle or
    hardcoded SQL is needed. Returns {} when there is no matching tab/state.
    """
    if not agent_id or ctx is None:
        return {}
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=40) or []
    except Exception:
        return {}
    for row in rows:
        if not isinstance(row, dict) or row.get("app_id") != _APP_ID:
            continue
        label = str(row.get("tab_label") or "")
        if tab_label and label and label != tab_label:
            continue
        raw = row.get("params")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (ValueError, TypeError):
                continue
        if not isinstance(raw, dict):
            continue
        state = raw.get("sets_state")
        if isinstance(state, str) and state.strip():
            try:
                parsed = json.loads(state)
            except (ValueError, TypeError):
                continue
            state = parsed if isinstance(parsed, dict) else None
        if isinstance(state, dict):
            return state
    return {}


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 120) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _clean_cell(value):
    """Return a JSON-safe, capped scalar for tab storage."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, _VALUES):
        return _clean_str(value, _CELL_CHARS)
    # dict/list (or anything exotic) -> capped JSON text
    try:
        s = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        s = str(value)
    return _clean_str(s, _CELL_CHARS)


def _parse_rows(raw):
    """Parse an explicit `rows` param. Returns (rows, valid)."""
    parsed = raw
    if isinstance(raw, str):
        if not raw.strip():
            return [], True
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return [], False
    if not isinstance(parsed, (list, tuple)):
        return [], False
    rows = []
    for item in parsed:
        if not isinstance(item, dict):
            return [], False
        row = {}
        for key, value in item.items():
            k = _clean_str(key, 64)
            if k and len(row) < _MAX_COLS:
                row[k] = _clean_cell(value)
        rows.append(row)
    return rows, True


from apps._lib.records import columns_of as _columns_of
from apps._lib.records import expand_state_projection as _expand_state_projection
from apps._lib.records import project_state_for_tab as _project_state_for_tab


def _signature(row: dict) -> tuple:
    return tuple(sorted((str(k), str(_clean_cell(v))) for k, v in row.items()))


def _key(value) -> str:
    return "" if value is None else str(value)


def _merge(left: dict, right: dict, on: str) -> dict:
    """Merge a right row into a left row, suffixing colliding columns."""
    merged = dict(left)
    for k, v in right.items():
        if k == on:
            continue
        if k in merged:
            merged[f"{k}_right"] = v
        else:
            merged[k] = v
    return merged


def _render_preview(columns: list[str], rows: list[dict], max_chars: int) -> str:
    if not rows:
        return "  (no rows)"
    lines = [" | ".join(columns)]
    for row in rows:
        lines.append(" | ".join(_clean_str(row.get(c), _CELL_CHARS) for c in columns))
    text, _, _, _ = truncate_lines("\n".join(lines), max_lines=30, max_chars=max_chars)
    return "\n".join(f"  {line}" for line in text.splitlines())


def _set_summaries(sets: dict) -> list[dict]:
    return [
        {"name": name, "rows": len(rows), "columns": _columns_of(rows)}
        for name, rows in sets.items()
    ]


def execute_data_join(
    *,
    sets=None,
    seed_sets=None,
    op="list",
    name="",
    rows=None,
    left="",
    right="",
    on="id",
    how="inner",
    max_sets=_DEFAULT_MAX_SETS,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_sets = _clamp_int(max_sets, _DEFAULT_MAX_SETS, 1, _HARD_MAX_SETS)
    max_rows = _clamp_int(max_rows, _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 200, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op if op in _VALID_OPS else "list"
    how = how if how in ("inner", "left", "right") else "inner"
    on = _clean_str(on, 64) or "id"
    name = _clean_str(name, 64)
    agent_id = _clean_str(agent_id, 64)
    deadline = time.monotonic() + timeout_seconds
    truncated = False

    state: dict[str, list[dict]] = {}
    if isinstance(sets, dict):
        for k, v in sets.items():
            key = _clean_str(k, 64)
            if key and isinstance(v, list):
                state[key] = [_clean_cell_row(r) for r in v if isinstance(r, dict)]
    if not state and seed_sets:
        if isinstance(seed_sets, str):
            try:
                seed_sets = json.loads(seed_sets)
            except (ValueError, TypeError):
                seed_sets = []
        if isinstance(seed_sets, (list, tuple)):
            for item in seed_sets:
                if not isinstance(item, dict):
                    continue
                key = _clean_str(item.get("name"), 64)
                seed_rows, ok = _parse_rows(item.get("rows"))
                if key and ok:
                    state[key] = seed_rows

    out_rows: list[dict] = []
    columns: list[str] = []
    error = ""

    def done(ok, err=""):
        capped = out_rows[:max_rows]
        if len(out_rows) > max_rows:
            nonlocal truncated
            truncated = True
        cols = columns or _columns_of(capped)
        preview = _render_preview(cols, capped, max_chars)
        return {
            "success": ok,
            "op": op,
            "sets": _set_summaries(state),
            "columns": cols,
            "rows": capped,
            "row_count": len(out_rows),
            "preview": preview,
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "sets_state": state,
            "past_action_summary": mark_truncated(
                f"data_join: {op} {left}+{right} -> {len(out_rows)} rows",
                truncated
            ) if ok else f"data_join failed: {err}",
        }

    if op == "load":
        if not name:
            return done(False, "op=load requires a non-empty 'name'.")
        parsed, ok = _parse_rows(rows)
        if not ok:
            return done(False, "op=load requires 'rows' to be a list of flat {column:value} dicts.")
        if name not in state and len(state) >= max_sets:
            # Issue #371: max_sets is a real bound — evict the oldest set.
            state.pop(next(iter(state)))
            truncated = True
        state[name] = parsed[:max_rows]
        if len(parsed) > max_rows:
            truncated = True
        out_rows = list(state[name])
        columns = _columns_of(out_rows)

    elif op == "join":
        lname, rname = _clean_str(left, 64), _clean_str(right, 64)
        if not lname or not rname:
            return done(False, "op=join requires 'left' and 'right' set names.")
        if lname not in state or rname not in state:
            return done(False, f"Unknown set: {lname if lname not in state else rname}.")
        lrows, rrows = state[lname], state[rname]
        lcols, rcols = _columns_of(lrows), _columns_of(rrows)
        if on not in lcols or on not in rcols:
            return done(False, f"Join key '{on}' is absent from one or both sets.")
        index: dict[str, list[dict]] = {}
        for row in rrows:
            index.setdefault(_key(row.get(on)), []).append(row)
        matched_right = set()
        for row in lrows:
            if time.monotonic() > deadline:
                truncated = True
                break
            matches = index.get(_key(row.get(on)), [])
            if matches:
                for rrow in matches:
                    matched_right.add(id(rrow))
                    out_rows.append(_merge(row, rrow, on))
            elif how == "left":
                filled = dict(row)
                for c in rcols:
                    if c != on and c not in filled:
                        filled[c] = None
                out_rows.append(filled)
        if how == "right":
            for rrow in rrows:
                if time.monotonic() > deadline:
                    truncated = True
                    break
                if id(rrow) in matched_right:
                    continue
                filled = {c: None for c in lcols}
                for k, v in rrow.items():
                    if k == on:
                        filled[k] = v
                    elif k in filled:
                        filled[f"{k}_right"] = v
                    else:
                        filled[k] = v
                out_rows.append(filled)
        columns = _columns_of(out_rows)

    elif op in ("union", "intersect", "dedupe"):
        if op == "dedupe":
            lname = _clean_str(left, 64) or _clean_str(name, 64)
            if not lname or lname not in state:
                return done(False, f"Unknown set: {lname or '(none)'}.")
            seen = set()
            for row in state[lname]:
                if time.monotonic() > deadline:
                    truncated = True
                    break
                sig = _key(row.get(on)) if on in row else _signature(row)
                if sig not in seen:
                    seen.add(sig)
                    out_rows.append(row)
        else:
            lname, rname = _clean_str(left, 64), _clean_str(right, 64)
            if not lname or not rname or lname not in state or rname not in state:
                return done(False, "op=union/intersect requires two known sets via 'left' and 'right'.")
            lsig = {_signature(r) for r in state[lname]}
            rsig = {_signature(r) for r in state[rname]}
            keep = lsig | rsig if op == "union" else lsig & rsig
            emitted = set()
            for row in state[lname] + state[rname]:
                if time.monotonic() > deadline:
                    truncated = True
                    break
                sig = _signature(row)
                if sig in keep and sig not in emitted:
                    emitted.add(sig)
                    out_rows.append(row)
        columns = _columns_of(out_rows)

    elif op == "clear":
        state = {}
        out_rows = []
        columns = []

    else:  # list — no mutation
        out_rows = []
        columns = []

    return done(True)


def _clean_cell_row(row: dict) -> dict:
    return {_clean_str(k, 64): _clean_cell(v) for k, v in row.items() if _clean_str(k, 64)}


def generate_data_join_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)
    agent = _clean_str(params.get("agent_id") or (result or {}).get("agent_id"), 64)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")

    def success_lines(res: dict):
        lines = [
            f"  Op: {res.get('op', 'list')}",
            f"  Sets: {len(res.get('sets', []))}",
            "  Columns: " + (", ".join(res.get("columns", [])) or "(none)"),
            f"  Rows: {res.get('row_count', 0)}" + (" (capped)" if res.get("truncated") else ""),
        ]
        sets = res.get("sets", [])
        if sets:
            lines.append("  Stored: " + ", ".join(
                f"{s['name']}({s['rows']})" for s in sets[:8]
            ))
        preview = res.get("preview", "")
        if preview:
            lines.append("")
            lines.extend(preview.splitlines()[:14])
        return lines

    text = build_interface(
        "data_join",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "load", "name": "a", "rows": [...]}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    out = finalize_interface(out, was_truncated)
    return out


class DataJoinHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_data_join_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id", "") or ""
        tab_label = params.get("_tab_label") or params.get("tab_label")
        key = _ledger_key(agent_id, tab_label)
        sets_in = params.get("sets_state")
        if isinstance(sets_in, str) and sets_in.strip():
            try:
                parsed = json.loads(sets_in)
            except (ValueError, TypeError):
                parsed = None
            sets_in = parsed if isinstance(parsed, dict) else None
        if not isinstance(sets_in, dict) or not sets_in:
            # Issue #302: the full registry lives in the app-owned record
            # store (tab params persist only a bounded projection). Rehydrate
            # full-fidelity state from the store first; the tab projection
            # is a lossy fallback for stores that predate this change.
            ctx = getattr(self, "ctx", None)
            if tab_label and ctx is not None:
                try:
                    store = ctx.app_store(str(agent_id or ""), _APP_ID)
                    full = store.get(f"tabsets:{tab_label}") if store is not None else None
                    if isinstance(full, dict) and isinstance(full.get("sets"), dict):
                        sets_in = full["sets"]
                except Exception:
                    pass
            if not isinstance(sets_in, dict) or not sets_in:
                # Tab params are authoritative (issue #115): read the persisted
                # state for THIS labeled tab through the injected context, never a
                # process-global dict that a restart wipes or that another tab of
                # the same app could overwrite. May be a bounded projection.
                sets_in = _expand_state_projection(_tab_sets_state(
                    getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or "")
                ))
        # Only tab-less/offline calls fall back to the in-process cache.
        if not sets_in and not tab_label:
            sets_in = _ledger_get(key).get("sets")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        result = execute_data_join(
            sets=sets_in,
            seed_sets=params.get("seedSets", params.get("seed_sets")),
            op=params.get("op", "list") or "list",
            name=params.get("name", "") or "",
            rows=params.get("rows"),
            left=params.get("left", "") or "",
            right=params.get("right", "") or "",
            on=params.get("on", "id") or "id",
            how=params.get("how", "inner") or "inner",
            max_sets=params.get("max_sets", config.get("max_sets", _DEFAULT_MAX_SETS)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        sets_out = result.get("sets_state", {})
        # Cache for tab-less calls only; a labeled tab re-reads its own params.
        _ledger_set(key, {"sets": sets_out})
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "sets_state"
            }
            # Issue #302: the renderer needs only preview/summaries/counts —
            # drop the full result rows from the persisted copy (the one-shot
            # execute result keeps them for tab-less callers).
            stored.pop("rows", None)
            # Issue #302: persist only the bounded projection in tab params
            # (re-read on every context rebuild); the full registry goes to
            # the app-owned store and is rehydrated above. Stale per-tab
            # store rows for closed tabs are pruned with one light id list.
            ctx = getattr(self, "ctx", None)
            if ctx is not None:
                try:
                    store = ctx.app_store(str(agent_id or ""), _APP_ID)
                    if store is not None:
                        rid = f"tabsets:{tab_label}"
                        store.put(rid, {"sets": sets_out})
                        try:
                            open_labels = {str(r.get("tab_label") or "") for r in
                                           (ctx.list_open_tabs(str(agent_id or "")) or [])
                                           if isinstance(r, dict) and r.get("app_id") == _APP_ID}
                            for other in store.list_ids():
                                if other.startswith("tabsets:") and other != rid:
                                    olabel = other[len("tabsets:"):]
                                    if olabel not in open_labels:
                                        store.delete(other)
                        except Exception:
                            pass
                except Exception:
                    pass
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {"result": stored,
                           "sets_state": _project_state_for_tab(sets_out)},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "data_join ran"
        return f"data_join failed: {result.get('error', 'unknown error')}"
