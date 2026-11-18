"""Deterministic offline pre-flight input-readiness gate for composed plans.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`check` walks a capped workflow/plan_validate step list and resolves every
required input to a literal, an earlier step's output, a named handoff_card card
or an available field — flagging unbound inputs and forward references — then
emits per-step rows, a ready verdict, resolved params and ready-to-paste
handoff_card / param_bridge / plan_validate / workflow / task_board params.
`set`/`run`/`list`/`clear` manage named plan snapshots.

Snapshots + the last report live in this app's own tab via ``_update_tabs`` —
the tab is the single source of truth (issue #115), so no process-global dict is
used. ``state_json`` is an explicit seed/transplant for self-tab read-back (the
replan / branch_merge pattern). It only reasons over supplied plans and emits
params — it never opens, runs or mutates another tab; no network/filesystem/
shell I/O. A field is never reported bound unless a concrete source exists.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_STEPS = 16
_HARD_MAX_STEPS = 40
_DEFAULT_MAX_FIELDS = 20
_HARD_MAX_FIELDS = 40
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 500
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("check", "set", "run", "list", "clear")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


# --------------------------------------------------------------------------- #
# small helpers (shared shape with sibling offline compose apps)
# --------------------------------------------------------------------------- #
def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _parse_int(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
    return default


def _clean_str(value, max_chars: int = 200, flags: Optional[dict] = None) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
    if was and isinstance(flags, dict):
        flags["truncated"] = True
    return text.strip()


def _json_line(obj, max_chars: int, flags: Optional[dict] = None) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        text = str(obj)
    text, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
    if was and isinstance(flags, dict):
        flags["truncated"] = True
    return text


def _parse_value(raw):
    """Return native value for a param (dict/list/native or JSON string), else None."""
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        try:
            return json.loads(s)
        except (ValueError, TypeError):
            return s if s[0] not in "[{" else None
    return None


def _empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _bad_json(raw) -> bool:
    """True for a string that looks like JSON but does not parse (clean error path)."""
    if not isinstance(raw, str):
        return False
    s = raw.strip()
    if not s or s[0] not in "[{":
        return False
    try:
        json.loads(s)
        return False
    except (ValueError, TypeError):
        return True


# --------------------------------------------------------------------------- #
# state (tab-authoritative; state_json is an explicit seed/transplant)
# --------------------------------------------------------------------------- #
def _seed_state(value) -> dict:
    empty = {"snapshots": {}, "current": "", "last": None}
    if isinstance(value, str):
        if not value.strip():
            return empty
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return empty
    if not isinstance(value, dict):
        return empty
    raw = value.get("snapshots")
    current = _clean_str(value.get("current"), 80)
    if not isinstance(raw, dict):
        if any(k in value for k in ("steps", "cards", "available")):
            raw = {current or "current": value}
            current = current or "current"
        else:
            raw = {}
    snapshots = {}
    for name, snap in list(raw.items())[:_HARD_MAX_STEPS]:
        key = _clean_str(name, 80)
        if not key or not isinstance(snap, dict):
            continue
        snapshots[key] = {k: snap.get(k) for k in (
            "steps", "cards", "available", "require_produces",
        )}
    if current not in snapshots:
        current = next(iter(snapshots), "")
    last = value.get("last")
    return {"snapshots": snapshots, "current": current,
            "last": last if isinstance(last, dict) else None}


def _state_str(state: dict) -> str:
    return _json_line(state, 20000)


# --------------------------------------------------------------------------- #
# decoding & normalization (deterministic)
# --------------------------------------------------------------------------- #
def _name_list(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if isinstance(value, dict):
        value = list(value.keys())
    if not isinstance(value, list):
        return []
    return [str(x).strip() for x in value if str(x).strip()]


def _clean_steps(raw, max_steps: int, max_fields: int, flags: dict):
    val = _parse_value(raw)
    if isinstance(val, dict):
        val = val.get("steps")
    if not isinstance(val, list):
        return [], False, "steps_json must be a JSON list of {label,needs?,produces?}."
    steps = []
    truncated = len(val) > max_steps
    for rec in val[:max_steps]:
        if isinstance(rec, str):
            rec = {"label": rec}
        if not isinstance(rec, dict):
            truncated = True
            continue
        label = _clean_str(rec.get("label") or rec.get("step") or rec.get("name"), 80, flags)
        if not label:
            truncated = True
            continue
        # needs + required merge into one ordered field-name list. A {name,source?}
        # map wins over a bare string; its source is a preferred resolution hint.
        fields = []
        for source_key in ("needs", "required"):
            for item in (_name_list(rec.get(source_key)) if not isinstance(rec.get(source_key), list)
                         else rec.get(source_key)):
                if isinstance(item, dict):
                    fname = _clean_str(item.get("name"), 80, flags)
                    hint = _clean_str(item.get("source"), 80, flags)
                else:
                    fname, hint = _clean_str(item, 80, flags), ""
                if fname and fname not in [f["name"] for f in fields]:
                    fields.append({"name": fname, "hint": hint})
        if len(fields) > max_fields:
            truncated = True
            fields = fields[:max_fields]
        params = rec.get("params") if isinstance(rec.get("params"), dict) else {}
        steps.append({
            "label": label,
            "app_id": _clean_str(rec.get("app_id"), 64, flags),
            "params": params,
            "fields": fields,
            "produces": _name_list(rec.get("produces")),
        })
    if not steps:
        return [], False, "steps_json must contain at least one step."
    return steps, truncated, None


def _clean_cards(raw, flags: dict):
    val = _parse_value(raw)
    if isinstance(val, dict):
        val = val.get("cards")
    if not isinstance(val, list):
        return []
    cards = {}
    for rec in val:
        if isinstance(rec, str):
            rec = {"name": rec}
        if not isinstance(rec, dict):
            continue
        name = _clean_str(rec.get("name"), 80, flags)
        if name:
            cards[name] = rec.get("value")
    return cards


# --------------------------------------------------------------------------- #
# core readiness check
# --------------------------------------------------------------------------- #
def _resolve_field(field, step, idx, steps, cards, available, flags, max_chars):
    """Resolve a required field -> (source, value, forward_by, reason)."""
    name = field["name"]
    hint = field.get("hint", "")
    params = step["params"]

    # (1) a non-empty literal param wins (empty string / None is unbound)
    if name in params and not _empty(params[name]):
        return "literal", params[name], None, "bound to a non-empty literal param"
    # (3) a named card, with its value substituted into resolved params
    if name in cards:
        return f"card:{name}", cards[name], None, "bound to a named card"
    # explicit source hint may promote card resolution by name
    if hint.startswith("card:"):
        cname = hint.split(":", 1)[1].strip()
        if cname in cards:
            return f"card:{cname}", cards[cname], None, "bound via source hint"
    # (2) an already-available field
    if name in available:
        return "available", None, None, "already available in context"
    # (4)/(5) produced by an earlier or later step
    producers = []
    for j, other in enumerate(steps):
        if name in other["produces"]:
            producers.append(j)
    earlier = [j for j in producers if j < idx]
    if earlier:
        return f"produced:{steps[earlier[0]]['label']}", None, None, "produced by an earlier step"
    if producers:
        # produced_by is the 1-based step number of the later producer.
        return "unbound", None, producers[0] + 1, "produced only by a later step"
    # (6) otherwise unbound
    return "unbound", None, None, "no literal, card, available field or producer"


def execute_check(
    *,
    state_json=None,
    op="check",
    name="default",
    steps=None,
    cards=None,
    available=None,
    require_produces=True,
    snapshot=None,
    max_steps=_DEFAULT_MAX_STEPS,
    max_fields=_DEFAULT_MAX_FIELDS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    flags = {"truncated": False}
    agent_id = _clean_str(agent_id, 64, flags)
    state = (_seed_state(state_json) if not _empty(state_json)
             else {"snapshots": {}, "current": "", "last": None})
    name = _clean_str(name, 80, flags) or "default"
    if op not in _VALID_OPS:
        return _done(op, name, False, f"Invalid op {op!r}; expected one of {list(_VALID_OPS)}.",
                     state, flags, agent_id)

    for key, value in (("max_steps", max_steps), ("max_fields", max_fields),
                       ("max_chars", max_chars), ("timeout_seconds", timeout_seconds)):
        if _parse_int(value) is None:
            return _done(op, name, False, f"{key} must be an integer.",
                         state, flags, agent_id)
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_fields = _clamp_int(max_fields, _DEFAULT_MAX_FIELDS, 1, _HARD_MAX_FIELDS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    deadline = time.monotonic() + timeout_seconds

    if op == "check":
        for label, raw in (("steps_json", steps), ("cards_json", cards),
                           ("available_json", available)):
            if _bad_json(raw):
                return _done(op, name, False, f"{label} is malformed JSON.",
                             state, flags, agent_id)

    if op == "clear":
        state = {"snapshots": {}, "current": "", "last": None}
        return _done(op, name, True, "", state, flags, agent_id,
                     extra={"report": "Cleared all plan_readiness snapshots."})
    if op == "list":
        rows = []
        for key, snap in state["snapshots"].items():
            rows.append({"label": key, "count": len(_parse_value(snap.get("steps")) or [])})
            if len(rows) >= max_steps:
                flags["truncated"] = True
                break
        summary = f"{len(state['snapshots'])} snapshot(s) stored; current={state.get('current') or '-'}."
        return _done(op, name, True, "", state, flags, agent_id,
                     extra={"report": _clean_str(summary, max_chars, flags), "rows": rows})

    if op == "set":
        snap = {"steps": steps, "cards": cards, "available": available,
                "require_produces": require_produces}
        if not _empty(snapshot):
            overlay = _parse_value(snapshot)
            if not isinstance(overlay, dict):
                return _done(op, name, False, "snapshot must be a JSON object.",
                             state, flags, agent_id)
            for key in snap:
                if key in overlay:
                    snap[key] = overlay[key]
            if overlay.get("name"):
                name = _clean_str(overlay.get("name"), 80, flags)
        state["snapshots"][name] = snap
        state["current"] = name
        count = len(_parse_value(snap.get("steps")) or [])
        return _done(op, name, True, "", state, flags, agent_id, extra={
            "report": _clean_str(f"Stored snapshot '{name}' with {count} step(s).", max_chars, flags),
        })

    if op == "run":
        key = name or state.get("current") or ""
        snap = state["snapshots"].get(key)
        if snap is None:
            return _done(op, name, False, f"No stored snapshot {key!r}; use op=set first.",
                         state, flags, agent_id)
        extra, err = _score(
            snap.get("steps"), snap.get("cards"), snap.get("available"),
            snap.get("require_produces", True), max_steps, max_fields, max_chars,
            deadline, flags,
        )
        if err:
            return _done(op, name, False, err, state, flags, agent_id)
        return _done(op, name, True, "", state, flags, agent_id, extra=extra)

    # op == "check": score supplied data
    extra, err = _score(steps, cards, available, require_produces,
                        max_steps, max_fields, max_chars, deadline, flags)
    if err:
        return _done(op, name, False, err, state, flags, agent_id)
    return _done(op, name, True, "", state, flags, agent_id, extra=extra)


def _score(steps_raw, cards_raw, available_raw, require_produces,
           max_steps, max_fields, max_chars, deadline, flags):
    steps, tr, err = _clean_steps(steps_raw, max_steps, max_fields, flags)
    flags["truncated"] = flags["truncated"] or tr
    if err:
        return None, err
    cards = _clean_cards(cards_raw, flags)
    available = _name_list(_parse_value(available_raw))
    ready_produces = _to_bool(require_produces, True)

    rows = []
    blocking = []
    forward_refs = []
    resolved_map = {}
    unbound_total = 0
    ready_count = 0

    for idx, step in enumerate(steps):
        if time.monotonic() > deadline:
            flags["truncated"] = True
            break
        unbound = []
        sources = {}
        forward = []
        resolved_params = dict(step["params"])
        for field in step["fields"]:
            source, value, forward_by, _reason = _resolve_field(
                field, step, idx, steps, cards, set(available), flags, max_chars)
            sources[field["name"]] = source
            if source == "unbound":
                if forward_by is not None:
                    forward.append({"step": idx + 1, "field": field["name"],
                                    "produced_by": forward_by})
                    if not ready_produces:
                        sources[field["name"]] = f"forward:{forward_by}"
                        resolved_params.setdefault(field["name"], "")
                        continue
                unbound.append(field["name"])
            elif source.startswith("card:"):
                resolved_params[field["name"]] = value
        unbound_total += len(unbound)
        forward_refs.extend(forward)
        step_ready = not unbound
        if step_ready:
            ready_count += 1
        else:
            blocking.append({"step": idx + 1, "label": step["label"], "unbound": unbound})
        resolved_map[step["label"]] = resolved_params
        rows.append({
            "step": idx + 1, "label": step["label"], "ready": step_ready,
            "unbound": unbound, "sources": sources,
            "reason": "all required inputs bound" if step_ready
                      else f"unbound: {', '.join(unbound)}",
        })

    step_count = len(rows)
    blocked_count = len(blocking)
    ready = step_count > 0 and blocked_count == 0

    resolved_json = _json_line(resolved_map, max(max_chars * max_steps, 600), flags)

    card_hint = _json_line(
        [{"op": "capture", "name": u, "value": ""}
         for b in blocking for u in b["unbound"]][:max_fields],
        max(max_chars * 4, 300), flags)
    bridge_hint = _json_line(
        {"op": "map", "source_json": resolved_map,
         "mapping_json": [{"target": k, "source_path": k} for k in resolved_map]},
        max(max_chars * 6, 300), flags)
    validate_hint = _json_line(
        {"steps": _json_line(steps, max(max_chars * max_steps, 600), flags)},
        max(max_chars * 6, 300), flags)
    workflow_hint = ""
    if ready:
        workflow_hint = _json_line(
            {"recipe": "custom", "stepsJson": _json_line(steps, max(max_chars * max_steps, 600), flags),
             "maxSteps": max_steps},
            max(max_chars * 8, 400), flags)
    task_hint = "\n".join(
        _json_line({"op": "add", "task": f"Capture {u} for {b['label']}"},
                   max(max_chars * 2, 200), flags)
        for b in blocking for u in b["unbound"]
    )

    report = (f"Steps: {step_count}  Ready: {ready_count}  Blocked: {blocked_count}  "
              f"Unbound: {unbound_total}  Forward: {len(forward_refs)}  "
              f"Ready: {'yes' if ready else 'no'}")
    return {
        "step_count": step_count, "ready_count": ready_count,
        "blocked_count": blocked_count, "unbound_count": unbound_total,
        "ready": ready, "rows": rows, "blocking_steps": blocking,
        "forward_refs": forward_refs[:max_fields],
        "resolved_params_json": resolved_json, "card_hint": card_hint,
        "bridge_hint": bridge_hint, "validate_hint": validate_hint,
        "workflow_hint": workflow_hint, "task_hint": task_hint,
        "report": _clean_str(report, max_chars, flags),
    }, None


def _done(op, name, ok, err, state, flags, agent_id, extra=None) -> dict:
    result = {
        "success": ok, "op": op, "name": name if op in ("set", "run") else "",
        "step_count": 0, "ready_count": 0, "blocked_count": 0, "unbound_count": 0,
        "ready": False, "rows": [], "blocking_steps": [], "forward_refs": [],
        "resolved_params_json": "{}", "card_hint": "", "bridge_hint": "",
        "validate_hint": "", "workflow_hint": "", "task_hint": "", "report": "",
        "truncated": flags["truncated"], "error": err, "agent_id": agent_id,
        "state_json": _state_str(state),
    }
    if extra:
        result.update(extra)
    result["past_action_summary"] = (
        f"plan_readiness: {op} -> steps={result.get('step_count', 0)} "
        f"blocked={result.get('blocked_count', 0)} "
        f"ready={'yes' if result.get('ready') else 'no'}"
    ) if ok else f"plan_readiness failed: {err}"
    return result


# --------------------------------------------------------------------------- #
# interface + handler
# --------------------------------------------------------------------------- #
def generate_plan_readiness_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    res = result if isinstance(result, dict) else {}

    request_lines = []
    agent = _clean_str(params.get("agent_id") or res.get("agent_id"), 64)
    if agent:
        request_lines.append(f"  Agent: {agent}")
    op = _clean_str(params.get("op") or res.get("op"), 24)
    if op:
        request_lines.append(f"  Op: {op}")

    def success_lines(r: dict):
        lines = [f"  {r.get('report', '')}"]
        for i, row in enumerate(r.get("rows", [])[:24]):
            if not isinstance(row, dict):
                continue
            unbound = row.get("unbound") or []
            lines.append(f"  {i + 1}. {row.get('label', '?')} "
                         f"{'ready' if row.get('ready') else 'blocked'}" +
                         (f" [{', '.join(str(x) for x in unbound)}]" if unbound else ""))
        if r.get("forward_refs"):
            fr = r["forward_refs"][0]
            lines.append(f"  Forward: {fr.get('field')} (step {fr.get('step')} "
                         f"needs step {fr.get('produced_by')})")
        if r.get("workflow_hint"):
            lines.append("  Next: " + _clean_str(r.get("workflow_hint"), 300))
        elif r.get("card_hint"):
            lines.append("  Next: " + _clean_str(r.get("card_hint"), 300))
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "plan_readiness", tab_label, request_lines,
        res if res else None, success_lines,
        'Not executed yet. Execute with {"steps_json":[{label,needs:[...],produces:[...]}]}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class PlanReadinessHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_plan_readiness_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "plan_readiness") or {}
            except Exception:
                config = {}
        if not isinstance(config, dict):
            config = {}

        state = params.get("state_json")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "plan_readiness" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("state_json")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_check(
            state_json=state,
            op=params.get("op", "check") or "check",
            name=params.get("name", "default") or "default",
            steps=params.get("steps_json"),
            cards=params.get("cards_json"),
            available=params.get("available_json"),
            require_produces=params.get(
                "require_produces", config.get("require_produces", True)),
            snapshot=params.get("snapshot"),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_fields=params.get("max_fields", config.get("max_fields", _DEFAULT_MAX_FIELDS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "state_json"
            }
            result["_update_tabs"] = [{
                "app_id": "plan_readiness",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "state_json": result.get("state_json", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "plan_readiness ran"
        return f"plan_readiness failed: {result.get('error', 'unknown error')}"


# --------------------------------------------------------------------------- #
# read-only live-tab fallback (duck-typed; mirrors branch_merge pattern)
# --------------------------------------------------------------------------- #
def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec, max_chars: int = 200) -> dict:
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
