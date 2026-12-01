"""Pre-launch binding and rehearsal for composed plans (ideate dept).

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
One `mode` param selects the rehearsal lens, all offline and read-only:

* ``readiness`` (folds plan_readiness): resolve every required step input to
  a literal, an earlier step's output, a named card or an available field;
  flag unbound inputs and forward refs; emit a ready verdict and handoffs.
* ``dryrun`` (folds plan_dryrun): expand ``{{label.field}}`` tokens from
  samples/produced values, type-check against an optional schema and name the
  first failure in a capped per-step trace.
* ``policy`` (folds plan_policy_gate): fold a fixed side-effect class input
  into per-step ``allowed|confirm_required|denied|unknown`` permit rows.

All three share one step-normalization / token-expansion walk and emit one
ready-to-paste workflow_params sketch when clean. The result is echoed into
this tab via _update_tabs (tab-authoritative, no process-global state). Never
executes steps, writes, opens other tabs or touches the network.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result

_APP_ID = "plan_rehearsal"
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 7000
_MODES = ("readiness", "dryrun", "policy")
_DEFAULT_MAX_STEPS = 12
_HARD_MAX_STEPS = 40
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 60
_DEFAULT_MAX_CHARS = 4000
_HARD_MAX_CHARS = 20000
_DECISIONS = ("allowed", "confirm_required", "denied", "unknown")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")
_PLACEHOLDER = "__placeholder__"
_TYPE_ALIAS = {"int": "integer", "float": "number", "bool": "boolean",
               "str": "string", "dict": "object", "none": "null"}
_VALID_EFFECTS = ("read_only", "guarded_write", "external_effect", "irreversible")
_POLICY_KEYS = frozenset({
    "deny_apps", "require_confirm_apps", "allow_depts", "max_external_effects",
    "require_confirm_for_irreversible", "strict_unknown",
})
# Advisory risk table (matched on "app.op" first, then app). Classification is
# data here; the classifier itself lives in the run_control safety survivor.
_READONLY = {"fetch_url", "web_search", "html_to_text", "feed_reader", "pdf_reader",
             "csv_table", "read_from_file", "list_directory", "file_search",
             "memory_search", "code_grep", "code_outline"}
_GUARDED = {"write_to_file", "edit_file", "patch_apply", "patch_apply.apply",
            "sqlite_query", "sqlite_query.exec", "python_sandbox", "python_sandbox.run",
            "git", "terminal", "terminal.run"}
_EXTERNAL = {"notify", "notify.send", "notify.flush", "http_api", "http_api.call",
             "agent_mail", "agent_mail.send", "agent_chat", "agent_chat.send",
             "reminder.set", "cron_job.add"}
_IRR = {"git.commit", "terminal.run", "python_sandbox.run", "python_sandbox.exec"}
_CONFIRM_WRITES = {"write_to_file", "edit_file", "patch_apply", "patch_apply.apply",
                   "git.commit", "terminal.run", "python_sandbox.run", "python_sandbox.exec"}


# --------------------------------------------------------------------------- #
# shared helpers
# --------------------------------------------------------------------------- #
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
    return text[:max_chars].strip()


def _json_line(obj, max_chars: int) -> str:
    """Variant: default=str + plain slice (no marker) (issue #158 stand-in).

    Local until gate lands apps._lib.output.json_line; keep output byte-identical.
    """
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        text = str(obj)
    return text[:max_chars]


def _decode(raw, kind, default):
    """Decode a dict/list from a native value or a JSON string; None on bad JSON."""
    if raw is None or raw == "":
        return default
    if isinstance(raw, kind):
        return kind(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return kind(parsed) if isinstance(parsed, kind) else None
    return None


def _names(value) -> list:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [value] if "name" in value else list(value.keys())
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _norm_steps(raw, max_steps: int, max_fields: int, flags: dict):
    """One shared step-normalization walk for readiness + dryrun.

    Returns (steps, truncated) or (None, False) on malformed input.
    """
    val = raw.get("steps") if isinstance(raw, dict) else raw
    if isinstance(val, str):
        try:
            val = json.loads(val)
        except (TypeError, ValueError):
            return None, False
    if not isinstance(val, list):
        return None, False
    steps = []
    truncated = len(val) > max_steps
    for rec in val[:max_steps]:
        if isinstance(rec, str):
            rec = {"label": rec}
        if not isinstance(rec, dict):
            truncated = True
            continue
        label = _clean_str(rec.get("label") or rec.get("tab_label") or rec.get("step")
                           or rec.get("name") or rec.get("app_id"), 80)
        if not label:
            truncated = True
            continue
        fields = []
        for key in ("needs", "required"):
            for item in _names(rec.get(key)):
                if isinstance(item, dict):
                    fname = _clean_str(item.get("name"), 80)
                    hint = _clean_str(item.get("source"), 80)
                else:
                    fname, hint = _clean_str(item, 80), ""
                if fname and fname not in [f["name"] for f in fields]:
                    fields.append({"name": fname, "hint": hint})
        if len(fields) > max_fields:
            truncated = True
            fields = fields[:max_fields]
        params = rec.get("params") if isinstance(rec.get("params"), dict) else {}
        steps.append({
            "label": label,
            "tab_label": _clean_str(rec.get("tab_label"), 80) or label,
            "app_id": _clean_str(rec.get("app_id"), 64),
            "op": _clean_str(rec.get("op"), 64),
            "params": params,
            "fields": fields,
            "produces": [_clean_str(x, 80) for x in _names(rec.get("produces"))],
            "effect": _clean_str(rec.get("effect"), 32),
        })
    if not steps:
        return None, False
    return steps, truncated


def _workflow_hint(steps, max_steps: int, max_chars: int) -> str:
    """One shared paste-ready workflow(recipe=custom) sketch."""
    payload = [{"app_id": s["app_id"], "tab_label": s["tab_label"], "params": s["params"]}
               for s in steps]
    # Issue #451: fixed ~2-3 KB bounds, not multiples of the display cap.
    steps_json = _json_line(payload, 3000)
    return _json_line({"recipe": "custom", "stepsJson": steps_json, "maxSteps": max_steps},
                      2000)


def _empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


# --------------------------------------------------------------------------- #
# readiness mode (folds plan_readiness)
# --------------------------------------------------------------------------- #
def _resolve_field(field, step, idx, steps, cards, available, require_produces):
    """Resolve a required field -> (source, value, forward_by)."""
    name = field["name"]
    hint = field.get("hint", "")
    params = step["params"]
    if name in params and not _empty(params[name]):
        return "literal", params[name], None
    if name in cards:
        return "card:" + name, cards[name], None
    if hint.startswith("card:"):
        cname = hint.split(":", 1)[1].strip()
        if cname in cards:
            return "card:" + cname, cards[cname], None
    if name in available:
        return "available", None, None
    producers = [j for j, other in enumerate(steps) if name in other["produces"]]
    earlier = [j for j in producers if j < idx]
    if earlier:
        return "produced:" + steps[earlier[0]]["label"], None, None
    if producers and not require_produces:
        return "forward:" + str(producers[0] + 1), None, producers[0] + 1
    if producers:
        return "unbound", None, producers[0] + 1
    return "unbound", None, None


def _readiness(params, opts, steps, truncated, max_rows, max_chars, agent_id) -> dict:
    cards_list = _decode(params.get("cards_json"), list, [])
    cards = {}
    if cards_list is not None:
        for rec in cards_list:
            if isinstance(rec, str):
                rec = {"name": rec}
            if isinstance(rec, dict):
                name = _clean_str(rec.get("name"), 80)
                if name:
                    cards[name] = rec.get("value")
    available_list = _decode(params.get("available_json"), list, [])
    available = {_clean_str(x, 80) for x in (available_list or []) if isinstance(x, str)}
    require_produces = params.get("require_produces", True) is not False

    rows = []
    blocking = []
    forward_refs = []
    resolved_map = {}
    unbound_total = 0
    ready_count = 0
    for idx, step in enumerate(steps):
        unbound = []
        sources = {}
        resolved_params = dict(step["params"])
        for field in step["fields"]:
            source, value, forward_by = _resolve_field(
                field, step, idx, steps, cards, available, require_produces)
            sources[field["name"]] = source
            if source == "unbound":
                if forward_by is not None:
                    forward_refs.append({"step": idx + 1, "field": field["name"],
                                         "produced_by": forward_by})
                unbound.append(field["name"])
            elif source.startswith("card:"):
                resolved_params[field["name"]] = value
        unbound_total += len(unbound)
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
                      else "unbound: " + ", ".join(unbound),
        })
    ready = bool(steps) and not blocking
    workflow_params = _workflow_hint(steps, len(steps), max_chars) if ready else ""
    card_hint = _json_line(
        [{"op": "capture", "name": u, "value": ""}
         for b in blocking for u in b["unbound"]][:max_rows], max(max_chars, 300))
    hints = {
        "card_hint": card_hint,
        "validate_hint": _json_line({"steps": steps[:max_rows]}, max(max_chars, 300)),
        "task_hint": "\n".join(
            _json_line({"op": "add", "task": f"Capture {u} for {b['label']}"}, 200)
            for b in blocking for u in b["unbound"]),
    }
    if len(rows) > max_rows or len(forward_refs) > max_rows:
        truncated = True
    report = (f"Steps: {len(rows)}  Ready: {ready_count}  Blocked: {len(blocking)}  "
              f"Unbound: {unbound_total}  Forward: {len(forward_refs)}  "
              f"Ready: {'yes' if ready else 'no'}")
    return {
        "success": True, "ready": ready, "rows": rows[:max_rows],
        "blocking_steps": blocking[:max_rows], "forward_refs": forward_refs[:max_rows],
        "workflow_params": workflow_params, "hints": hints, "report": report,
        "resolved_params_json": _json_line(resolved_map, 3000),
        "truncated": truncated, "error": "", "agent_id": agent_id,
        "past_action_summary": (
            f"plan_rehearsal/readiness: steps={len(rows)} blocked={len(blocking)} "
            f"ready={'yes' if ready else 'no'}"),
    }


# --------------------------------------------------------------------------- #
# dryrun mode (folds plan_dryrun) — token/type expansion over the same steps
# --------------------------------------------------------------------------- #
def _placeholder(kind) -> dict:
    return {_PLACEHOLDER: True, "t": str(kind)}


def _is_placeholder(value) -> bool:
    return isinstance(value, dict) and value.get(_PLACEHOLDER) is True


def _canon_type(kind) -> str:
    k = str(kind).strip().lower()
    return _TYPE_ALIAS.get(k, k)


def _infer_type(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return "null"


def _type_compat(actual, declared) -> bool:
    actual, declared = _canon_type(actual), _canon_type(declared)
    return actual == declared or (declared == "number" and actual == "integer")


def _type_matches(value, declared) -> bool:
    kind = value.get("t", "") if _is_placeholder(value) else _infer_type(value)
    return _type_compat(kind, declared)


def _display(value, max_chars: int) -> str:
    text = f"<{_canon_type(value.get('t', ''))}>" if _is_placeholder(value) else (
        value if isinstance(value, str) else _json_line(value, max_chars))
    return text[:max_chars]


def _expand_text(text, known: dict, seen: set, cap: int):
    """Return (expanded, resolved_pairs, unresolved_tokens, truncated)."""
    out, last = [], 0
    pairs, unresolved = [], []
    truncated, count = False, 0
    for match in _TOKEN_RE.finditer(text):
        if count >= 20:
            truncated = True
            break
        count += 1
        core = match.group(1)
        if "." not in core:
            out.append(text[last:match.end()])
            last = match.end()
            continue
        label, field = core.split(".", 1)
        token = "{{%s.%s}}" % (label, field)
        if label in seen and field in known.get(label, {}):
            value = known[label][field]
            out.extend((text[last:match.start()], _display(value, cap)))
            last = match.end()
            pairs.append((token, value))
        else:
            out.append(text[last:match.end()])
            last = match.end()
            unresolved.append(token)
    out.append(text[last:])
    return "".join(out), pairs, unresolved, truncated


def _dryrun(params, opts, steps, truncated, max_rows, max_chars, agent_id) -> dict:
    samples = _decode(params.get("samples_json"), dict, {})
    produces = _decode(opts.get("produces_json"), dict, {})
    schema = _decode(params.get("schema_json"), dict, {})
    if samples is None or produces is None or schema is None:
        return _fail("dryrun", agent_id, "samples_json/produces_json/schema_json must be JSON objects.")
    strict = opts.get("strict", True) is not False
    cap = _clamp_int(opts.get("max_value_chars"), 80, 1, 200)

    known = {}
    for label, fields in samples.items():
        if isinstance(fields, dict):
            known.setdefault(str(label), {}).update(fields)
    for label, fields in produces.items():
        if isinstance(fields, dict):
            bucket = known.setdefault(str(label), {})
            for field, kind in fields.items():
                bucket.setdefault(field, _placeholder(kind))

    trace, issues = [], []
    seen = set()
    resolved_count = 0
    first_failure = 0
    for idx, step in enumerate(steps):
        app_id = step["app_id"]
        resolved_params, effective, eff_token = {}, {}, {}
        reasons = []

        def record(param, token, reason):
            row = {"step": idx + 1, "app_id": app_id, "param": param, "token": token,
                   "reason": reason, "severity": "error" if strict else "warning"}
            reasons.append("%s: %s" % (param or token or "?", reason))
            if len(issues) < max_rows:
                issues.append(row)
            else:
                flags[0] = True

        flags = [truncated]
        for key, value in step["params"].items():
            name = _clean_str(key, 80)
            if isinstance(value, str):
                expanded, pairs, unresolved, t = _expand_text(value, known, seen, cap)
                flags[0] = flags[0] or t
                resolved_params[name] = _display(expanded, cap)
                if pairs:
                    effective[name], eff_token[name] = pairs[0][1], pairs[0][0]
                    resolved_count += len(pairs)
                else:
                    effective[name] = expanded
                for token in unresolved:
                    record(name, token, "%s not produced by any earlier step" % token.strip("{}"))
            else:
                resolved_params[name] = _display(value, cap)
                effective[name] = value
        schema_for = schema.get(app_id)
        if isinstance(schema_for, dict):
            for pname, declared in schema_for.items():
                name = _clean_str(pname, 80)
                if name in effective and not _type_matches(effective[name], declared):
                    got = (_canon_type(effective[name].get("t", "")) if _is_placeholder(effective[name])
                           else _infer_type(effective[name]))
                    record(name, eff_token.get(name, ""),
                           "expected %s got %s" % (_canon_type(declared), got))
        truncated = flags[0]
        if first_failure == 0 and any(r["step"] == idx + 1 and r["severity"] == "error" for r in issues):
            first_failure = idx + 1
        trace.append({"step": idx + 1, "app_id": app_id,
                      "resolved_params": resolved_params,
                      "resolved": sorted({r["token"] for r in issues
                                          if r["step"] == idx + 1 and r["token"]}),
                      "issues": reasons[:max_rows]})
        seen.add(step["tab_label"])

    dry_ok = not any(r.get("severity") == "error" for r in issues)
    workflow_params = _workflow_hint(steps, len(steps), max_chars) if dry_ok else ""
    report = (f"Steps: {len(trace)}  Resolved: {resolved_count}  Issues: {len(issues)}  "
              f"Dry OK: {'yes' if dry_ok else 'no'}  First failure: {first_failure}")
    return {
        "success": True, "dry_ok": dry_ok, "rows": trace, "trace": trace,
        "issues": issues, "first_failure": first_failure, "step_count": len(trace),
        "workflow_params": workflow_params, "hints": {"workflow_params": workflow_params},
        "report": report, "truncated": truncated, "error": "", "agent_id": agent_id,
        "past_action_summary": (
            f"plan_rehearsal/dryrun: dry_ok={'yes' if dry_ok else 'no'} "
            f"steps={len(trace)} first_failure={first_failure}"),
    }


# --------------------------------------------------------------------------- #
# policy mode (folds plan_policy_gate) — one permit fold over effect classes
# --------------------------------------------------------------------------- #
def _clean_policy(raw) -> Optional[dict]:
    parsed = _decode(raw, dict, {})
    if parsed is None or not isinstance(parsed, dict):
        return None
    if not (_POLICY_KEYS & set(parsed)):
        return None
    deny, confirm_apps, depts = [], [], []
    for item in _names(parsed.get("deny_apps")):
        val = _clean_str(item, 64)
        if val and val not in deny:
            deny.append(val)
    for item in _names(parsed.get("require_confirm_apps")):
        val = _clean_str(item, 64)
        if val and val not in confirm_apps:
            confirm_apps.append(val)
    for item in _names(parsed.get("allow_depts")):
        val = _clean_str(item, 48).lower()
        if val and val not in depts:
            depts.append(val)
    max_ext = parsed.get("max_external_effects")
    if max_ext is not None and not isinstance(max_ext, bool):
        try:
            max_ext = max(0, min(100, int(max_ext)))
        except (TypeError, ValueError):
            return None
    else:
        max_ext = None
    return {
        "deny_apps": deny, "require_confirm_apps": confirm_apps, "allow_depts": depts,
        "max_external_effects": max_ext,
        "require_confirm_for_irreversible": parsed.get("require_confirm_for_irreversible") is True,
        "strict_unknown": parsed.get("strict_unknown") is True,
    }


def _policy_input(state_raw, opts) -> Optional[dict]:
    state = _decode(state_raw, dict, {})
    if state:
        if _POLICY_KEYS & set(state):
            return _clean_policy(state)
        for spec in state.values():
            if isinstance(spec, dict):
                cleaned = _clean_policy(spec)
                if cleaned is not None:
                    return cleaned
    return _clean_policy(opts)


def _effect_for(app_id: str, step_op: str, confirm: bool) -> Optional[str]:
    app_id, step_op = _clean_str(app_id, 64).lower(), _clean_str(step_op, 64).lower()
    key = f"{app_id}.{step_op}" if step_op else app_id
    for candidate in (key, app_id):
        if not candidate:
            continue
        if candidate in _EXTERNAL:
            return "external_effect"
        if candidate in _IRR:
            return ("guarded_write" if candidate in _CONFIRM_WRITES and confirm else "irreversible")
        if candidate in _GUARDED:
            return "guarded_write"
        if candidate in _READONLY:
            return "read_only"
    return None


def _decide(app_id, step_op, effect, dept, policy, external_count):
    """Return (decision, rule, reason) in fixed priority order."""
    key = f"{app_id}.{step_op}" if step_op else app_id
    if app_id in policy["deny_apps"] or key in policy["deny_apps"]:
        return "denied", "deny_apps", "matched deny_apps"
    if policy["allow_depts"]:
        if not dept:
            return "unknown", "allow_depts", "dept unknown (allow_depts set)"
        if dept not in policy["allow_depts"]:
            return "denied", "allow_depts", f"dept '{dept}' not in allow_depts"
    if effect == "external_effect" and policy["max_external_effects"] is not None \
            and external_count >= policy["max_external_effects"]:
        return "denied", "max_external_effects", "external-effect budget exhausted"
    if app_id in policy["require_confirm_apps"] or key in policy["require_confirm_apps"]:
        return "confirm_required", "require_confirm_apps", "matched require_confirm_apps"
    if effect == "irreversible" and policy["require_confirm_for_irreversible"]:
        return "confirm_required", "require_confirm_for_irreversible", "irreversible step requires confirm"
    if effect == "read_only":
        return "allowed", "risk_table", "read-only app (no side effects assumed)"
    if effect == "guarded_write":
        return "allowed", "risk_table", "guarded write (confirm honored at app)"
    if effect in ("external_effect", "irreversible"):
        return "confirm_required", "risk_table", f"{effect} requires confirm"
    return "unknown", "risk_table", "app not in risk table - unclassified side effects (confirm before replay)"


def _policy_mode(params, opts, steps, truncated, max_rows, max_chars, agent_id) -> dict:
    policy = _policy_input(params.get("policies_state"), opts)
    if policy is None:
        # Issue #394: dead-end message — tell the agent exactly what to supply.
        return _fail("policy", agent_id, "policy mode needs policy fields in opts_json "
                     "(deny_apps, require_confirm_apps, allow_depts, max_external_effects, "
                     "require_confirm_for_irreversible, strict_unknown) or a policies_state snapshot.")
    effect_map = {}
    for row in (opts.get("effects") or []):
        if isinstance(row, dict):
            label = _clean_str(row.get("label") or row.get("step"), 80)
            eff = _clean_str(row.get("effect"), 32)
            if label and eff in _VALID_EFFECTS:
                effect_map[label] = eff
    depts = {}
    for app, dept in _decode(opts.get("app_depts"), dict, {}).items():
        depts[_clean_str(app, 64).lower()] = _clean_str(dept, 48).lower()

    permits, counts, denied, confirm = [], {d: 0 for d in _DECISIONS}, [], []
    external_count = 0
    for idx, step in enumerate(steps):
        label = step["label"]
        app_id = step["app_id"]
        confirm_flag = step["params"].get("confirm") is True
        effect = effect_map.get(label) or step["effect"] or _effect_for(
            app_id, step["op"], confirm_flag)
        if effect and effect not in _VALID_EFFECTS:
            return _fail("policy", agent_id, f"Invalid effect for step '{label}': {effect!r}.")
        dept = _clean_str(step["params"].get("dept"), 48).lower() or depts.get(app_id.lower())
        decision, rule, reason = _decide(app_id, step["op"], effect, dept, policy, external_count)
        if effect == "external_effect":
            external_count += 1
        counts[decision] += 1
        if decision == "denied" and len(denied) < max_rows:
            denied.append(label)
        if decision == "confirm_required" and len(confirm) < max_rows:
            confirm.append(label)
        permits.append({"label": label, "app_id": app_id, "decision": decision,
                        "rule": rule, "reason": _clean_str(reason, max_chars)})
    if len(permits) > max_rows:
        truncated = True
    # Fail closed: an unclassified step is never silently "permitted".
    # strict_unknown only controls how loudly unknowns are surfaced; it must
    # not be the switch that makes an unsafe plan look safe to a human.
    counts["unclassified"] = counts["unknown"]
    permitted = counts["denied"] == 0 and counts["unknown"] == 0
    ready = permitted and counts["confirm_required"] == 0 and counts["unknown"] == 0
    hints = {
        "branch_hint": _json_line({"op": "eval", "name": "plan_rehearsal_permit",
                                   "context": {"permitted": permitted, "ready": ready,
                                               "denied": counts["denied"]}}, max(max_chars, 300)),
        "plan_hint": _json_line({"steps": steps[:max_rows]}, max(max_chars, 300)),
        "gate_hint": _json_line({"op": "score", "results": {
            "plan_rehearsal": {"permitted": permitted, "safe": ready}}}, max(max_chars, 300)),
    }
    report = (f"Steps: {len(permits)}  Allowed: {counts['allowed']}  "
              f"Confirm: {counts['confirm_required']}  Denied: {counts['denied']}  "
              f"Unknown: {counts['unknown']}  Unclassified: {counts['unclassified']}  "
              f"Permitted: {'yes' if permitted else 'no'}")
    return {
        "success": True, "permitted": permitted, "ready": ready, "rows": permits[:max_rows],
        "permits": permits[:max_rows], "counts": counts, "denied": denied, "confirm": confirm,
        "workflow_params": "", "hints": hints, "report": report,
        "truncated": truncated, "error": "", "agent_id": agent_id,
        "past_action_summary": (
            f"plan_rehearsal/policy: steps={len(permits)} denied={len(denied)} "
            f"permitted={permitted}"),
    }


# --------------------------------------------------------------------------- #
# interface + handler
# --------------------------------------------------------------------------- #
def _fail(mode, agent_id, error) -> dict:
    return failure_result("plan_rehearsal", error,
                          defaults={"mode": mode, "ready": False, "dry_ok": False, "permitted": False, "rows": [], "trace": [], "permits": [], "hints": {}, "report": "", "workflow_params": "", "agent_id": agent_id},
                          summary=f"plan_rehearsal failed: {error}")


def generate_plan_rehearsal_interface(params: dict, tab_label: Optional[str] = None) -> str:
    result = tab_result(params)
    res = result if isinstance(result, dict) else {}
    mode = _clean_str(params.get("mode") or res.get("mode"), 24) or "readiness"
    request_lines = [f"  Mode: {mode}"]
    agent = _clean_str(params.get("agent_id") or res.get("agent_id"), 64)
    if agent:
        request_lines.append(f"  Agent: {agent}")

    def success_lines(r: dict):
        lines = [f"  {r.get('report', '')}"]
        if mode == "readiness":
            for i, row in enumerate(r.get("rows", [])[:20]):
                if isinstance(row, dict):
                    unbound = row.get("unbound") or []
                    lines.append(f"  {i + 1}. {row.get('label', '?')} "
                                 f"{'ready' if row.get('ready') else 'blocked'}" +
                                 (f" [{', '.join(str(x) for x in unbound)}]" if unbound else ""))
            if r.get("forward_refs"):
                fr = r["forward_refs"][0]
                lines.append(f"  Forward: {fr.get('field')} (step {fr.get('step')} "
                             f"needs step {fr.get('produced_by')})")
            nxt = (r.get("workflow_params") or (r.get("hints") or {}).get("card_hint"))
            if nxt:
                lines.append("  Next: " + _clean_str(nxt, 300))
        elif mode == "dryrun":
            for row in r.get("trace", [])[:20]:
                if isinstance(row, dict):
                    lines.append(f"  step {row.get('step')} {row.get('app_id')}: "
                                 f"{_json_line(row.get('resolved_params', {}), 260)}")
            for row in r.get("issues", [])[:12]:
                if isinstance(row, dict):
                    lines.append(f"  issue: s{row.get('step')} "
                                 f"{row.get('param') or row.get('token')} — {row.get('reason')}")
            # Issue #541: same bound the readiness mode already uses.
            if r.get("workflow_params"):
                lines.append(f"  Workflow: {_clean_str(r['workflow_params'], 300)}")
        else:
            counts = r.get("counts") or {}
            for row in r.get("permits", [])[:20]:
                if isinstance(row, dict):
                    lines.append(f"  {row.get('decision', '?')} {row.get('label', '?')} "
                                 f"({row.get('app_id') or '-'}) — {row.get('reason', '')}")
            lines.append(f"  Denied: {', '.join(str(x) for x in r.get('denied', []))}")
            nxt = (r.get("hints") or {}).get("branch_hint")
            if nxt:
                lines.append("  Next: " + _clean_str(nxt, 300))
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        _APP_ID, tab_label, request_lines, res if res else None, success_lines,
        'Not executed yet. Execute with {"mode":"readiness|dryrun|policy","steps":'
        '"[{\\"label\\":\\"s1\\",\\"app_id\\":\\"fetch_url\\",\\"needs\\":[\\"url\\"]}]"}',
    )
    out, _, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS)
    return out


class PlanRehearsalHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_plan_rehearsal_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        mode = _clean_str(params.get("mode") or "readiness", 24).lower()
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if mode not in _MODES:
            return _fail(mode, agent_id, f"Unknown mode: {mode!r}.")
        max_steps = _clamp_int(params.get("max_steps"), _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
        max_rows = _clamp_int(params.get("max_rows"), _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
        max_chars = _clamp_int(params.get("max_chars"), _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
        # Per-agent config supplies defaults; an explicit call value still wins.
        cfg = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        if params.get("max_steps") is None:
            max_steps = _clamp_int(cfg.get("max_steps"), _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
        if params.get("max_rows") is None:
            max_rows = _clamp_int(cfg.get("max_rows"), _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
        if params.get("max_chars") is None:
            max_chars = _clamp_int(cfg.get("max_chars"), _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
        opts = _decode(params.get("opts_json"), dict, {})
        if opts is None:
            return _fail(mode, agent_id, "opts_json must be a JSON object.")
        raw_steps = params.get("steps")
        if _empty(raw_steps):
            raw_steps = params.get("steps_json")
        if _empty(raw_steps):
            return _fail(mode, agent_id, "steps must be a non-empty JSON list of step objects.")

        steps, truncated = _norm_steps(raw_steps, max_steps, max_rows, {})
        if steps is None:
            return _fail(mode, agent_id, "steps must be a JSON list of step objects.")
        try:
            if mode == "readiness":
                res = _readiness(params, opts, steps, truncated, max_rows, max_chars, agent_id)
            elif mode == "dryrun":
                res = _dryrun(params, opts, steps, truncated, max_rows, max_chars, agent_id)
            else:
                res = _policy_mode(params, opts, steps, truncated, max_rows, max_chars, agent_id)
        except Exception as e:  # noqa: BLE001
            res = _fail(mode, agent_id, str(e))
        if isinstance(res, dict):
            res["mode"] = mode
        if tab_label and res.get("success"):
            stored = {k: v for k, v in res.items() if not k.startswith("_")}
            res["_update_tabs"] = [{"app_id": _APP_ID, "tab_label": tab_label,
                                    "params": {"result": stored, "agent_id": agent_id}}]
        return res

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return action_summary(result, _APP_ID, f"{_APP_ID}: {result.get('mode', '?')} ran")
