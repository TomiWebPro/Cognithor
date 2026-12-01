"""Shared tab-authoritative state helpers for app handlers."""
from __future__ import annotations

import json
from typing import Any, Callable, Optional


def _row_field(row: Any, key: str, default: Any = None) -> Any:
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default


def own_tab_state(ctx: Any, agent_id: str, app_id: str, tab_label: Optional[str],
                  state_key: str, *, max_tabs: int = 40,
                  json_string: bool = False, skip_empty: bool = False) -> dict:
    """Read this app's own persisted tab state via the sanctioned accessor.

    Scans ``ctx.list_open_tabs`` for this ``app_id`` (and ``tab_label`` when
    given) and returns the ``state_key`` dict from its params, else ``{}``.
    With ``json_string=True`` the state value may be a JSON-encoded string
    (decoded; falsy decodes are skipped like a missing key).
    With ``skip_empty=True`` empty-dict states are skipped instead of returned.
    Read-only and bounded by ``max_tabs``.
    """
    if not agent_id:
        return {}
    # Issue #537: when a label is given and the context offers the precise
    # lookup, read that tab directly — the capped prefix scan below can miss
    # it once the agent has many tabs open, and no fallback may substitute
    # another tab's state. Contexts without the delegate keep the scan path.
    if tab_label and callable(getattr(ctx, "find_open_tab", None)):
        try:
            row = ctx.find_open_tab(agent_id, app_id, tab_label)
        except Exception:
            row = None
        if not isinstance(row, dict):
            return {}
        raw_params = row.get("params")
        if isinstance(raw_params, str):
            try:
                p = json.loads(raw_params) if raw_params else {}
            except (ValueError, TypeError):
                return {}
        elif isinstance(raw_params, dict):
            p = raw_params
        else:
            return {}
        if not isinstance(p, dict):
            return {}
        value = p.get(state_key)
        if json_string and isinstance(value, str):
            try:
                value = json.loads(value) if value else {}
            except (ValueError, TypeError):
                return {}
        if isinstance(value, dict) and (value or not (skip_empty or json_string)):
            return dict(value)
        return {}
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=max_tabs) or []
    except Exception:
        return {}
    for row in rows or []:
        try:
            row_app = str(_row_field(row, "app_id", "") or "")
            label = str(_row_field(row, "tab_label", "") or "")
            raw_params = _row_field(row, "params", None)
            if isinstance(raw_params, str):
                try:
                    p = json.loads(raw_params) if raw_params else {}
                except (ValueError, TypeError):
                    continue
            elif isinstance(raw_params, dict):
                p = raw_params
            else:
                continue
        except Exception:
            continue
        if row_app != app_id:
            continue
        if tab_label and label and label != tab_label:
            continue
        if not isinstance(p, dict):
            continue
        value = p.get(state_key)
        if json_string and isinstance(value, str):
            try:
                value = json.loads(value) if value else {}
            except (ValueError, TypeError):
                continue
        if not isinstance(value, dict):
            continue
        if value or not (skip_empty or json_string):
            return dict(value)
    return {}


def load_tab_state(params: dict, ctx: Any, agent_id: str, state_key: str,
                   state_map: Optional[dict], *, tab_label: Optional[str] = None,
                   json_string: bool = False, app_id: str = "",
                   tab_authoritative: bool = False) -> dict:
    """Resolve working state: inline params, then tab, then module ``state_map``.

    Mirrors the canonical per-app execute preamble: a non-empty inline dict
    (or JSON-string seed when ``json_string``) wins; else the tab-authoritative
    state; else the module map. With ``tab_authoritative`` the module map is
    skipped when a tab label is present (a tab that never echoed state reads
    as empty rather than inheriting another tab's entry). Never raises.
    """
    label = tab_label if tab_label is not None else (
        params.get("_tab_label") or params.get("tab_label"))
    raw = params.get(state_key) if isinstance(params, dict) else None
    state: dict = {}
    if isinstance(raw, dict) and raw:
        state = dict(raw)
    elif json_string and isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict) and parsed:
            state = dict(parsed)
    if not state and app_id:
        state = own_tab_state(ctx, agent_id, app_id, label, state_key,
                              json_string=json_string)
    if not state and state_map is not None and not (tab_authoritative and label):
        key = (agent_id or "", label or "")
        state = dict(state_map.get(key, {}) or {})
    return state


def commit_tab_state(result: dict, params: dict, *, app_id: str, state_key: str,
                     new_state: dict, state_map: dict,
                     ok: Optional[Callable[[dict], bool]] = None,
                     extra_params: Optional[dict] = None,
                     fallback_state: Optional[dict] = None,
                     drop_keys: tuple = ()) -> dict:
    """Commit ``new_state`` on success; preserve prior state on failure.

    On success (``ok(result)`` true, default ``result.get("success")``) stores
    ``new_state`` in ``state_map`` and echoes it via ``_update_tabs`` when a
    labeled tab is open. On failure the stored state is left untouched and the
    echoed copy is ``fallback_state`` (usually the working state the op saw)
    or the stored state when omitted, plus ``has_executed``/``last_error``.
    ``drop_keys`` are popped from the labeled-tab result (tab-authoritative
    state echo; tab-less callers keep the full shape).
    """
    ok_fn = ok or (lambda r: bool(r.get("success")))
    agent_id = params.get("agent_id", "")
    tab_label = params.get("_tab_label") or params.get("tab_label")
    key = (agent_id or "", tab_label or "")
    succeeded = bool(ok_fn(result))
    if succeeded:
        state_map[key] = dict(new_state)
        echo = dict(new_state)
    else:
        base = fallback_state if fallback_state is not None else state_map.get(key, {})
        echo = dict(base or {})
        echo["has_executed"] = True
        echo["last_error"] = result.get("error", "")
    if tab_label:
        tab_params: dict[str, Any] = {state_key: echo}
        if extra_params:
            tab_params.update(extra_params)
        result["_update_tabs"] = [{
            "app_id": app_id, "tab_label": tab_label, "params": tab_params,
        }]
        for _k in drop_keys:
            result.pop(_k, None)
    return result
