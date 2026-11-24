"""Per-agent tab-state variable store for composing apps.

Extension-only: imports are limited to AppHandler + apps._lib.*. Cards are
{card_name: {field: value}} held in an explicit `cards_state` param that is
echoed to this tab via _update_tabs after every op — the tab is the single
source of truth (issue #115), so no process-global dict is used. An explicit
`value` dict is the offline/human capture path; a live-tab read through the
injected context (preferring the accepted apps/_lib/tabs.py helper) is the
optional source path. No filesystem/network I/O and no code execution.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_CARDS = 10
_HARD_MAX_CARDS = 20
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_DEFAULT_KEYS = "success,status,error,path,url,match_count,tab_id"
_MAX_KEYS = 16
_INTERFACE_LINES = 24
_VALID_OPS = ("capture", "list", "get", "bind", "remove", "clear")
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


def _capped_value(value, max_chars: int):
    """Return (JSON-safe capped scalar, was_truncated) for tab storage."""
    if value is None or isinstance(value, bool) or isinstance(value, (int, float)):
        return value, False
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text).strip()
    out, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return out, was or out.strip() != text


def _parse_obj(raw):
    """Parse a dict-or-JSON-string param into a dict (or None)."""
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return {}


def _parse_keys(raw) -> list[str]:
    text = _DEFAULT_KEYS if raw is None else str(raw)
    keys = []
    for part in text.split(","):
        key = part.strip()
        if key and key not in keys and len(keys) < _MAX_KEYS:
            keys.append(key)
    return keys


def _state_from(raw) -> dict:
    parsed = _parse_obj(raw)
    return parsed if isinstance(parsed, dict) else {}


def _summarise_cards(cards: dict) -> list[dict]:
    return [{"name": name, "fields": dict(fields)} for name, fields in cards.items()]


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _live_tabs(ctx, agent_id: str, max_tabs: int = 40) -> list[dict]:
    """Read the agent's open tabs through the injected context (read-only).

    Prefers the accepted _lib/tabs.py helper once landed; till then tries
    mgr.list_open_apps then the read-only DB handle other apps use.
    """
    if not agent_id:
        return []
    list_tabs = getattr(ctx, "list_open_tabs", None)
    if callable(list_tabs):
        try:
            rows = list_tabs(agent_id, max_tabs=max_tabs)
            if isinstance(rows, list):
                return [_normalise_tab(r) for r in rows]
        except Exception:
            pass

    mgr = getattr(ctx, "_agent_app_mgr", None)
    records = None
    finder = getattr(mgr, "list_open_apps", None)
    if callable(finder):
        try:
            records = finder(agent_id)
        except Exception:
            records = None
    if records is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                records = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, max_tabs),
                )
            except Exception:
                records = None
    return [_normalise_tab(r) for r in (records or [])]


def _normalise_tab(rec) -> dict:
    app_id = _clean_str(_field(rec, "app_id"), 64)
    params = {}
    raw_params = _field(rec, "params")
    if isinstance(raw_params, dict):
        # A context/tab record can carry already-decoded params (the requested
        # _lib/tabs helper and edit_plan/toolchain_probe do this). json.loads on
        # a dict raises TypeError, which silently dropped all tab state here.
        # De-drift to the shared normalise_tab semantics (issue #129).
        params = raw_params
    elif raw_params:
        try:
            params = json.loads(raw_params) or {}
        except (ValueError, TypeError):
            params = {}
    if not isinstance(params, dict):
        params = {}
    return {
        "app_id": app_id,
        "tab_label": _clean_str(_field(rec, "tab_label"), 80) or None,
        "params": params,
    }


def _find_tab(tabs: list[dict], tab_label: str, app_id: str = "") -> Optional[dict]:
    tab_label = _clean_str(tab_label, 80)
    app_id = _clean_str(app_id, 64)
    for tab in tabs:
        if tab_label and (tab.get("tab_label") == tab_label or tab.get("app_id") == tab_label):
            return tab
    for tab in tabs:
        if app_id and tab.get("app_id") == app_id:
            return tab
    return None


def execute_handoff_card(
    *,
    cards=None,
    seed_cards=None,
    op="list",
    name="",
    value=None,
    live_fields=None,
    app_id="",
    param_map=None,
    keys=_DEFAULT_KEYS,
    max_cards=_DEFAULT_MAX_CARDS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=5,
    agent_id="",
) -> dict:
    max_cards = _clamp_int(max_cards, _DEFAULT_MAX_CARDS, 1, _HARD_MAX_CARDS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, 5, 1, 30)
    op = op if op in _VALID_OPS else "list"
    name = _clean_str(name, 64)
    app_id = _clean_str(app_id, 64)
    keys = _parse_keys(keys)
    deadline = time.monotonic() + timeout_seconds
    truncated = False

    state = _state_from(cards)
    if not state and seed_cards:
        state = _state_from(seed_cards)
    out_card: Optional[dict] = None
    binding = ""
    error = ""

    def done(ok, err=""):
        return {
            "success": ok,
            "op": op,
            "cards": _summarise_cards(state),
            "card_count": len(state),
            "card": out_card,
            "binding": binding,
            "error": err,
            "truncated": truncated,
            "agent_id": agent_id,
            "cards_state": state,
            "past_action_summary": (
                f"handoff_card: {op} -> cards={len(state)}"
                + (f" bind={app_id}" if app_id else "")
                + (" (truncated)" if truncated else "")
            ) if ok else f"handoff_card failed: {err}",
        }

    if op == "capture":
        if not name:
            return done(False, "op=capture requires a non-empty 'name'.")
        explicit = _parse_obj(value) if value is not None else None
        if explicit is not None:
            # Offline/human path: the agent chose these fields explicitly, so
            # keep all of them (bounded), not just the live-read allowlist.
            items = list(explicit.items())[:_MAX_KEYS]
        elif isinstance(live_fields, dict):
            # Live path: only ever pull the allowlisted result fields, never
            # bulky body/content/matches fields.
            items = [(key, live_fields[key]) for key in keys if key in live_fields]
        else:
            return done(False, "op=capture requires an explicit 'value' dict or a live tab (agent_id + tab_label).")
        fields = {}
        for key, raw in items:
            if time.monotonic() > deadline:
                truncated = True
                break
            capped, was_truncated = _capped_value(raw, max_chars)
            fields[_clean_str(key, 64)] = capped
            truncated = truncated or was_truncated
        if not fields:
            return done(False, "No fields captured (check 'keys' and the source).")
        if name not in state and len(state) >= max_cards:
            # bounded: evict the oldest card before adding a new one
            for oldest in list(state)[: max(1, max_cards // 4)]:
                state.pop(oldest, None)
            truncated = True
        state[name] = fields

    elif op == "get":
        if not name:
            return done(False, "op=get requires a non-empty 'name'.")
        if name not in state:
            return done(False, f"Unknown card: {name}.")
        out_card = dict(state[name])

    elif op == "bind":
        if not name or not app_id:
            return done(False, "op=bind requires 'name' and 'app_id'.")
        mapping = _parse_obj(param_map)
        if not mapping:
            return done(False, "op=bind requires a non-empty 'param_map'.")
        if name not in state:
            return done(False, f"Unknown card: {name}.")
        card = state[name]
        params_out = {}
        for target, field in mapping.items():
            field_name = _clean_str(field, 64)
            if field_name not in card:
                return done(False, f"Card '{name}' has no field '{field_name}'.")
            params_out[_clean_str(target, 64)] = card[field_name]
        binding, was_truncated, _ = truncate_text(
            json.dumps(params_out, ensure_ascii=False, separators=(",", ":")),
            max_chars=max_chars,
            marker="...",
        )
        truncated = truncated or was_truncated

    elif op == "remove":
        if not name:
            return done(False, "op=remove requires a non-empty 'name'.")
        if name not in state:
            return done(False, f"Unknown card: {name}.")
        state.pop(name, None)

    elif op == "clear":
        state = {}

    # op == "list" — no mutation
    return done(True, error)


def generate_handoff_card_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    agent = _clean_str(params.get("agent_id") or (result or {}).get("agent_id"), 64)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    if params.get("op"):
        request_lines.append(f"  Op: {params.get('op')}")
    if params.get("name"):
        request_lines.append(f"  Name: {_clean_str(params.get('name'), 64)}")

    def success_lines(res: dict):
        lines = [f"  Cards: {res.get('card_count', len(res.get('cards', [])))}"]
        for card in res.get("cards", [])[:12]:
            fields = card.get("fields", {}) if isinstance(card, dict) else {}
            preview = ", ".join(
                f"{k}={_clean_str(v, 40)}" for k, v in list(fields.items())[:5]
            )
            lines.append(f"  - {card.get('name')}: {{{preview}}}")
        if res.get("card"):
            summary, _, _ = truncate_text(
                json.dumps(res["card"], ensure_ascii=False, separators=(",", ":")),
                max_chars=200, marker="...",
            )
            lines.append(f"  Card: {summary}")
        if res.get("binding"):
            lines.append(f"  Binding: {res['binding']}")
        if res.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "handoff_card",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "capture", "name": "src1", "value": {...}}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class HandoffCardHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_handoff_card_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        op = params.get("op", "list") or "list"

        # Canonical state: explicit param first, else read it back from this
        # app's own open tab (tabs are the source of truth — no module global).
        # Issue #119: `_live_tabs` falls back to a full read of every open tab
        # (all columns) plus a JSON parse of each tab's params. Both the state
        # recovery and live-capture paths need the same rows, so load them once
        # and reuse instead of paying for two identical full-store scans.
        tabs = None
        state = params.get("cards_state")
        if not isinstance(state, dict):
            state = {}
            if tabs is None:
                tabs = _live_tabs(ctx, agent_id)
            for tab in tabs:
                if tab.get("app_id") == "handoff_card" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("cards_state")
                    if isinstance(candidate, dict):
                        state = candidate
                        break

        # Live capture: pull allowlisted fields from a chosen open tab's result.
        live_fields = None
        value = params.get("value")
        has_explicit = _parse_obj(value) is not None if value is not None else False
        if op == "capture" and not has_explicit and agent_id:
            if tabs is None:
                tabs = _live_tabs(ctx, agent_id)
            tab = _find_tab(
                tabs,
                tab_label or params.get("tab_label"),
                params.get("sourceApp", "") or "",
            )
            if tab is not None:
                res = tab["params"].get("result") or tab["params"].get("last_result")
                if isinstance(res, dict):
                    live_fields = res

        result = execute_handoff_card(
            cards=state,
            seed_cards=params.get("seedCards", params.get("seed_cards")),
            op=op,
            name=params.get("name", "") or "",
            value=value,
            live_fields=live_fields,
            app_id=params.get("app_id", "") or "",
            param_map=params.get("param_map"),
            keys=params.get("keys", _DEFAULT_KEYS),
            max_cards=params.get("max_cards", config.get("max_cards", _DEFAULT_MAX_CARDS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", 5),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "cards_state"
            }
            result["_update_tabs"] = [{
                "app_id": "handoff_card",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "cards_state": result["cards_state"],
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "handoff_card ran"
        return f"handoff_card failed: {result.get('error', 'unknown error')}"
