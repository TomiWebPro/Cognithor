"""Per-agent tab-state memoization ledger for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
A capped snapshot of result fields is keyed by (app_id, canonicalized params),
so identical app calls can reuse a stored value instead of re-executing.
State lives in this app's own tab and is echoed via _update_tabs (issue #115:
no module global). Deterministic, stdlib only, no I/O — the target app is
never called and no other tab is mutated.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_ENTRIES = 40
_HARD_MAX_ENTRIES = 100
_DEFAULT_MAX_FIELDS = 16
_HARD_MAX_FIELDS = 40
_DEFAULT_MAX_CHARS = 400
_HARD_MAX_CHARS = 2000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_KEY_PREFIX = 12
_VALID_OPS = ("put", "get", "reuse", "list", "clear")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 120) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _parse_object(raw, field: str):
    """Return (dict, error). Missing/empty is {}."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {}, ""
    if isinstance(raw, dict):
        return dict(raw), ""
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return {}, f"{field} must be a JSON object."
        if not isinstance(parsed, dict):
            return {}, f"{field} must be a JSON object."
        return parsed, ""
    return {}, f"{field} must be a JSON object."


def _cap_value(value, max_chars: int, deadline: float, flags: dict, depth: int = 0):
    """Recursively cap a value: strings/lists/dicts bounded, scalars kept."""
    if time.monotonic() > deadline:
        flags["truncated"] = True
        return ""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        capped, was, _ = truncate_text(value, max_chars=max_chars, marker="...")
        flags["truncated"] = flags["truncated"] or was
        return capped
    if depth >= 6:
        flags["truncated"] = True
        return _clean_str(value, max_chars)
    if isinstance(value, list):
        if len(value) > 32:
            flags["truncated"] = True
        return [_cap_value(v, max_chars, deadline, flags, depth + 1) for v in value[:32]]
    if isinstance(value, dict):
        if len(value) > 32:
            flags["truncated"] = True
        out = {}
        for k in sorted(value.keys(), key=lambda x: str(x))[:32]:
            out[_clean_str(k, 80)] = _cap_value(value[k], max_chars, deadline, flags, depth + 1)
        return out
    capped, was, _ = truncate_text(str(value), max_chars=max_chars, marker="...")
    flags["truncated"] = flags["truncated"] or was
    return capped


def _canonical(value, max_chars: int, deadline: float, flags: dict, depth: int = 0):
    """Canonical form: sorted dict keys, capped strings/lists, order-stable."""
    return _cap_value(value, max_chars, deadline, flags, depth)


def _hash_key(app_id: str, params: dict, max_chars: int, deadline: float, flags: dict) -> str:
    canonical_params = _canonical(params, max_chars, deadline, flags)
    payload = json.dumps(
        {"app_id": app_id, "params": canonical_params},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _seed_state(value, max_entries: int, max_fields: int, max_chars: int,
                deadline: float, flags: dict):
    """Parse a state_seed into {turn, miss_count, entries}; explicit seed wins."""
    state = {"turn": 0, "miss_count": 0, "entries": {}}
    if isinstance(value, str):
        if not value.strip():
            return state
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            flags["truncated"] = True
            return state
    if not isinstance(value, dict):
        return state
    state["turn"] = _clamp_int(value.get("turn", 0), 0, 0, 10 ** 9)
    state["miss_count"] = _clamp_int(value.get("miss_count", 0), 0, 0, 10 ** 9)
    raw_entries = value.get("entries", {})
    if not isinstance(raw_entries, dict):
        return state
    if len(raw_entries) > max_entries:
        flags["truncated"] = True
    for full_key, rec in list(raw_entries.items())[:max_entries]:
        if time.monotonic() > deadline:
            flags["truncated"] = True
            break
        if not isinstance(rec, dict):
            continue
        fields, err = _parse_object(rec.get("fields", {}), "fields")
        if err:
            fields = {}
        fields = _cap_value(fields, max_chars, deadline, flags)
        if not isinstance(fields, dict):
            fields = {}
        if len(fields) > max_fields:
            flags["truncated"] = True
            fields = dict(list(fields.items())[:max_fields])
        params, err = _parse_object(rec.get("params", {}), "params")
        if err:
            params = {}
        state["entries"][_clean_str(full_key, 100)] = {
            "app_id": _clean_str(rec.get("app_id"), 80),
            "params": _canonical(params, max_chars, deadline, flags),
            "fields": fields,
            "tab_ref": _clean_str(rec.get("tab_ref"), 120),
            "hits": _clamp_int(rec.get("hits", 0), 0, 0, 10 ** 9),
            "last_turn": _clamp_int(rec.get("last_turn", 0), 0, 0, 10 ** 9),
        }
    return state


def _state_str(state: dict) -> str:
    return _json_line(state, 24000)


def _entry_view(full_key: str, rec: dict) -> dict:
    return {
        "key": full_key[:_KEY_PREFIX],
        "app_id": rec.get("app_id", ""),
        "params": rec.get("params", {}),
        "fields": rec.get("fields", {}),
        "tab_ref": rec.get("tab_ref", ""),
        "hits": rec.get("hits", 0),
        "last_turn": rec.get("last_turn", 0),
    }


def _report(state: dict, max_chars: int) -> str:
    entries = state["entries"]
    hits = sum(r.get("hits", 0) for r in entries.values())
    lines = [
        f"Entries: {len(entries)}  Hits: {hits}  Misses: {state['miss_count']}",
    ]
    top = sorted(entries.items(), key=lambda kv: (-kv[1].get("hits", 0), kv[1].get("last_turn", 0)))[:5]
    for full_key, rec in top:
        lines.append(
            f"  ↻ {rec.get('app_id', '')}({full_key[:_KEY_PREFIX]}) "
            f"×{rec.get('hits', 0)} last={rec.get('last_turn', 0)}"
        )
    capped, _, _ = truncate_text("\n".join(lines), max_chars=max_chars, marker="...")
    return capped


def _prune(entries: dict, max_entries: int) -> bool:
    """Drop the entry with the oldest last_turn (insertion order breaks ties)."""
    if len(entries) <= max_entries:
        return False
    oldest_key = None
    oldest_turn = None
    for key, rec in entries.items():
        turn = rec.get("last_turn", 0)
        if oldest_turn is None or turn < oldest_turn:
            oldest_key, oldest_turn = key, turn
    if oldest_key is not None:
        entries.pop(oldest_key, None)
    return True


def execute_step_memo(
    *,
    state_seed=None,
    op="get",
    app_id="",
    params=None,
    result=None,
    fields=None,
    tab_ref="",
    turn=0,
    max_entries=_DEFAULT_MAX_ENTRIES,
    max_fields=_DEFAULT_MAX_FIELDS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_entries = _clamp_int(max_entries, _DEFAULT_MAX_ENTRIES, 1, _HARD_MAX_ENTRIES)
    max_fields = _clamp_int(max_fields, _DEFAULT_MAX_FIELDS, 1, _HARD_MAX_FIELDS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    invalid_op = op not in _VALID_OPS
    op = op if not invalid_op else "get"
    app_id = _clean_str(app_id, 80)
    flags = {"truncated": False}
    deadline = time.monotonic() + timeout_seconds
    state = _seed_state(state_seed, max_entries, max_fields, max_chars, deadline, flags)
    entries = state["entries"]

    def done(ok, err="", *, key="", hit=False, entry=None, values=None,
             reuse_hint="", entry_rows=None):
        truncated = flags["truncated"]
        report = _report(state, max_chars)
        return {
            "success": ok,
            "op": op,
            "key": key,
            "hit": hit,
            "entry": entry or {},
            "values": values or {},
            "reuse_hint": reuse_hint,
            "entries": entry_rows or [],
            "hit_count": sum(r.get("hits", 0) for r in entries.values()),
            "miss_count": state["miss_count"],
            "report": report,
            "truncated": truncated,
            "error": err,
            "agent_id": _clean_str(agent_id, 64),
            "state_seed": _state_str(state),
            "past_action_summary": (
                f"step_memo: {op} key={key or '-'} hit={bool(hit)} "
                f"entries={len(entries)} hits={sum(r.get('hits', 0) for r in entries.values())} "
                f"misses={state['miss_count']}"
            ) if ok else f"step_memo failed: {err}",
        }

    if invalid_op:
        return done(False, "Unknown op; use put|get|reuse|list|clear.")

    if op == "clear":
        if app_id and params is not None:
            parsed, err = _parse_object(params, "params")
            if err:
                return done(False, err)
            full_key = _hash_key(app_id, parsed, max_chars, deadline, flags)
            if full_key in entries:
                entries.pop(full_key, None)
        else:
            state["entries"] = {}
            entries = state["entries"]
        return done(True)

    if op == "list":
        rows = []
        for full_key, rec in list(entries.items())[:max_entries]:
            if time.monotonic() > deadline:
                flags["truncated"] = True
                break
            rows.append({
                "key": full_key[:_KEY_PREFIX],
                "app_id": rec.get("app_id", ""),
                "hits": rec.get("hits", 0),
                "last_turn": rec.get("last_turn", 0),
            })
        if len(entries) > len(rows):
            flags["truncated"] = True
        return done(True, entry_rows=rows)

    # put / get / reuse all need a key: app_id + canonical params.
    if not app_id:
        return done(False, "app_id is required for put/get/reuse.")
    parsed_params, err = _parse_object(params, "params")
    if err:
        return done(False, err)
    full_key = _hash_key(app_id, parsed_params, max_chars, deadline, flags)
    prefix = full_key[:_KEY_PREFIX]

    if op == "put":
        raw_result, err = _parse_object(result, "result")
        if err:
            return done(False, err)
        if not raw_result:
            return done(False, "result is required for put.")
        if fields is not None:
            if not isinstance(fields, (list, tuple)):
                return done(False, "fields must be a list of result field names.")
            if len(fields) > max_fields:
                flags["truncated"] = True
            names = [_clean_str(f, 80) for f in fields[:max_fields]]
            names = [n for n in names if n]
            subset = {n: raw_result[n] for n in names if n in raw_result}
        else:
            subset = dict(raw_result)
        if len(subset) > max_fields:
            flags["truncated"] = True
            subset = dict(list(subset.items())[:max_fields])
        capped_fields = _cap_value(subset, max_chars, deadline, flags)
        if not isinstance(capped_fields, dict):
            capped_fields = {}
        prev = entries.get(full_key)
        hits = 0
        if prev is not None and prev.get("fields") == capped_fields:
            hits = prev.get("hits", 0)
        state["turn"] = state.get("turn", 0) + 1
        rec = {
            "app_id": app_id,
            "params": _canonical(parsed_params, max_chars, deadline, flags),
            "fields": capped_fields,
            "tab_ref": _clean_str(tab_ref, 120),
            "hits": hits,
            "last_turn": _clamp_int(turn, state["turn"], 0, 10 ** 9) or state["turn"],
        }
        if full_key not in entries and len(entries) >= max_entries:
            flags["truncated"] = _prune(entries, max_entries) or flags["truncated"]
        entries[full_key] = rec
        return done(True, key=prefix, entry=_entry_view(full_key, rec))

    # get / reuse
    rec = entries.get(full_key)
    if rec is None:
        state["miss_count"] = state.get("miss_count", 0) + 1
        return done(True, key=prefix, hit=False)
    rec["hits"] = rec.get("hits", 0) + 1
    values = rec.get("fields", {})
    entry = _entry_view(full_key, rec)
    reuse_hint = ""
    if op == "reuse":
        capture = {}
        for name, value in list(values.items())[:max_fields]:
            capture[_clean_str(name, 80)] = value
        reuse_hint = _json_line({"op": "capture", "name": f"memo_{prefix}", "value": capture}, max_chars * 20)
    return done(True, key=prefix, hit=True, entry=entry, values=values, reuse_hint=reuse_hint)


def generate_step_memo_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    res = result if isinstance(result, dict) else {}
    agent = _clean_str(params.get("agent_id") or res.get("agent_id"), 64)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op') or 'get', 24)}")
    request_lines.append(f"  App: {_clean_str(params.get('app_id') or res.get('app_id') or '-', 80)}")

    def success_lines(r: dict):
        lines = [f"  {_clean_str(r.get('report'), 400)}"]
        if r.get("hit"):
            values = _json_line(r.get("values", {}), 300)
            lines.append(f"  Hit: {_clean_str(r.get('key'), 20)}  Values: {values}")
        if r.get("reuse_hint"):
            lines.append(f"  Reuse: {_clean_str(r.get('reuse_hint'), 400)}")
        for row in (r.get("entries") or [])[:8]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  {row.get('key')} {row.get('app_id')} ×{row.get('hits', 0)} "
                f"last={row.get('last_turn', 0)}"
            )
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "step_memo",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op":"put","app_id":"fetch_url","params":{"url":"https://example.com/a"},"result":{"title":"A","status":200}} then {"op":"get",...}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class StepMemoHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_step_memo_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "step_memo") or {}
            except Exception:
                config = {}
        if not isinstance(config, dict):
            config = {}

        state = params.get("state_seed")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "step_memo" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("state_seed")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_step_memo(
            state_seed=state,
            op=params.get("op", "get") or "get",
            app_id=params.get("app_id", ""),
            params=params.get("params"),
            result=params.get("result"),
            fields=params.get("fields"),
            tab_ref=params.get("tab_ref", ""),
            turn=params.get("turn", 0),
            max_entries=params.get("max_entries", config.get("max_entries", _DEFAULT_MAX_ENTRIES)),
            max_fields=params.get("max_fields", config.get("max_fields", _DEFAULT_MAX_FIELDS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k not in ("state_seed",)
            }
            result["_update_tabs"] = [{
                "app_id": "step_memo",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "state_seed": result.get("state_seed", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "step_memo ran"
        return f"step_memo failed: {result.get('error', 'unknown error')}"


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec, max_chars: int = 240) -> dict:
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
    if not agent_id or ctx is None:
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
