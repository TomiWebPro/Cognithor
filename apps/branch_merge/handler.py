"""Deterministic offline post-run branch-result reconciler for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`merge` gathers each field's values from successful branches (the
stage_digest/run_log shape) with provenance, resolves conflicts by a declared
strategy and emits a merged value map, a conflict audit trail, an unresolved
list, a ready flag and ready-to-paste handoff_card / param_bridge / answer_draft
/ change_scorecard params. `set`/`run`/`list`/`clear` manage named snapshots.

Snapshots + the last report live in this app's own tab via ``_update_tabs`` —
the tab is the single source of truth (issue #115), so no process-global dict is
used. It only reasons over supplied branch results and emits params — it never
opens, runs or mutates another tab; no network/filesystem/shell I/O. Absence of
consensus is never a fabricated winner; unresolved fields stay unresolved.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_BRANCHES = 8
_HARD_MAX_BRANCHES = 20
_DEFAULT_MAX_FIELDS = 16
_HARD_MAX_FIELDS = 40
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 500
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("merge", "set", "run", "list", "clear")
_VALID_STRATEGIES = ("all_agree", "majority", "first_success", "by_label", "prefer", "union")
_DEFAULT_STRATEGY = "all_agree"
_DEFAULT_SUCCESS_STATUSES = "ok,done,success,passed"
_CLAIM_TOKEN_RE = re.compile(r"claim|verdict|severity|supported|refuted|confidence", re.I)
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


def _as_list(raw):
    val = _parse_value(raw)
    if val is None or val == "" or val == [] or val == {}:
        return []
    return val if isinstance(val, list) else None


def _as_dict(raw):
    val = _parse_value(raw)
    if val is None or val == "" or val == [] or val == {}:
        return {}
    return val if isinstance(val, dict) else None


def _empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _canon(value) -> str:
    """Canonical comparison key: dict key order insensitive, type preserved."""
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return repr(value)


def _name_list(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if isinstance(value, dict):
        value = list(value.keys())
    if not isinstance(value, list):
        return []
    return [str(x).strip() for x in value if str(x).strip()]


def _resolve_path(obj, dotted: str):
    """Resolve a dotted path within a result; return (value, found)."""
    if not dotted:
        return obj, True
    cur = obj
    for seg in str(dotted).split("."):
        seg = seg.strip()
        if not seg:
            continue
        if isinstance(cur, dict) and seg in cur:
            cur = cur[seg]
        elif isinstance(cur, list) and seg.isdigit() and int(seg) < len(cur):
            cur = cur[int(seg)]
        else:
            return None, False
    return cur, True


# --------------------------------------------------------------------------- #
# state (tab-authoritative; state_json is an explicit seed/transplant)
# --------------------------------------------------------------------------- #
def _seed_state(value) -> dict:
    empty = {"snapshots": {}, "current": ""}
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
        if any(k in value for k in ("branches", "fields")):
            raw = {"current": value}
            current = "current"
        else:
            raw = {}
    snapshots = {}
    for name, snap in list(raw.items())[:_HARD_MAX_BRANCHES]:
        key = _clean_str(name, 80)
        if not key or not isinstance(snap, dict):
            continue
        snapshots[key] = {k: snap.get(k) for k in (
            "branches", "fields", "strategy", "success_statuses",
        )}
    if current not in snapshots:
        current = next(iter(snapshots), "")
    return {"snapshots": snapshots, "current": current}


def _state_str(state: dict) -> str:
    return _json_line(state, 20000)


# --------------------------------------------------------------------------- #
# parsing
# --------------------------------------------------------------------------- #
def _clean_branches(raw, max_branches: int, flags: dict):
    val = _parse_value(raw)
    if _empty(val):
        return [], False, "branches_json must be a non-empty JSON list of branches."
    if isinstance(val, dict):
        val = val.get("branches")
    if not isinstance(val, list):
        return [], False, "branches_json must be a JSON list of {label,status,result}."
    out = []
    truncated = len(val) > max_branches
    for rec in val[:max_branches]:
        if not isinstance(rec, dict):
            truncated = True
            continue
        label = _clean_str(rec.get("label") or rec.get("step") or rec.get("name"), 80, flags)
        if not label:
            truncated = True
            continue
        status = _clean_str(rec.get("status"), 32, flags).lower()
        result = rec.get("result")
        if isinstance(result, str):
            decoded = _parse_value(result)
            if decoded is not None:
                result = decoded
        out.append({"label": label, "status": status, "result": result})
    return out, truncated, None


def _clean_fields(raw, max_fields: int, flags: dict, default_strategy: str):
    val = _parse_value(raw)
    if _empty(val):
        return [], False, None
    if isinstance(val, dict):
        val = val.get("fields")
    if not isinstance(val, list):
        return [], False, "fields_json must be a JSON list of field rules."
    out = []
    truncated = len(val) > max_fields
    for rec in val[:max_fields]:
        if isinstance(rec, str):
            rec = {"name": rec}
        if not isinstance(rec, dict):
            truncated = True
            continue
        name = _clean_str(rec.get("name") or rec.get("field"), 80, flags)
        if not name:
            truncated = True
            continue
        strategy = _clean_str(rec.get("strategy"), 24, flags).lower() or default_strategy
        if strategy not in _VALID_STRATEGIES:
            strategy = default_strategy
        out.append({
            "name": name,
            "source_path": _clean_str(rec.get("source_path"), 120, flags),
            "strategy": strategy,
            "required": _to_bool(rec.get("required"), False),
            "default": rec.get("default"),
            "has_default": "default" in rec,
            "labels": _name_list(rec.get("labels")),
            "priority": _name_list(rec.get("priority")),
        })
    return out, truncated, None


def _autodetect_fields(branches: list[dict], max_fields: int, flags: dict,
                       default_strategy: str) -> list[dict]:
    names: list[str] = []
    for b in branches:
        res = b.get("result")
        if isinstance(res, dict):
            for k in res:
                key = _clean_str(k, 80, flags)
                if key and key not in names:
                    names.append(key)
                    if len(names) >= max_fields:
                        flags["truncated"] = True
                        break
        if len(names) >= max_fields:
            break
    return [{
        "name": n, "source_path": "", "strategy": default_strategy,
        "required": False, "default": None, "has_default": False,
        "labels": [], "priority": [],
    } for n in names]


def _field_values(field: dict, branches: list[dict]) -> list[dict]:
    vals = []
    for b in branches:
        res = b.get("result")
        if field["source_path"]:
            got, found = _resolve_path(res, field["source_path"])
            if found:
                vals.append({"label": b["label"], "value": got})
            continue
        if isinstance(res, dict):
            if field["name"] in res:
                vals.append({"label": b["label"], "value": res[field["name"]]})
        elif res is not None:
            vals.append({"label": b["label"], "value": res})
    return vals


def _distinct(values: list[dict]) -> list:
    seen = set()
    out = []
    for v in values:
        key = _canon(v["value"])
        if key not in seen:
            seen.add(key)
            out.append(v["value"])
    return out


# --------------------------------------------------------------------------- #
# resolution strategies
# --------------------------------------------------------------------------- #
def _resolve_field(field: dict, values: list[dict], max_chars: int, flags: dict):
    """Return (resolved, winner_value, winner_label, reason)."""
    if not values:
        if field["has_default"]:
            return True, field["default"], "", "default applied"
        return False, None, "", "no successful branch supplied this field"

    distinct = _distinct(values)
    if len(distinct) == 1:
        return True, distinct[0], values[0]["label"], "all values agree"

    strategy = field["strategy"]
    winner = None
    wlabel = ""
    resolved = False
    if strategy == "all_agree":
        reason = "values disagree; all_agree requires consensus"
    elif strategy == "first_success":
        winner, wlabel, resolved = values[0]["value"], values[0]["label"], True
        reason = "first successful branch"
    elif strategy == "majority":
        counts: dict[str, list] = {}
        for v in values:
            key = _canon(v["value"])
            if key not in counts:
                counts[key] = [0, v["value"], v["label"]]
            counts[key][0] += 1
        total = len(values)
        best_key = max(counts, key=lambda k: counts[k][0])  # first on ties
        count, winner, wlabel = counts[best_key]
        if count * 2 > total:
            resolved = True
            reason = f"majority ({count}/{total})"
        else:
            winner = None
            wlabel = ""
            reason = f"no strict majority ({count}/{total})"
    elif strategy in ("by_label", "prefer"):
        labels = field["labels"] if strategy == "by_label" else field["priority"]
        labels = labels or field["priority"] or field["labels"]
        for lbl in labels:
            for v in values:
                if v["label"].lower() == str(lbl).lower():
                    winner, wlabel, resolved = v["value"], v["label"], True
                    break
            if resolved:
                break
        reason = f"preferred label {wlabel}" if resolved else "no preferred label present"
    elif strategy == "union":
        out = []
        seen = set()
        for v in values:
            val = v["value"]
            items = val if isinstance(val, list) else [val]
            for item in items:
                key = _canon(item)
                if key not in seen:
                    seen.add(key)
                    out.append(item)
        winner, resolved = out, True
        reason = f"union of {len(out)} distinct value(s)"
    else:  # pragma: no cover - fields already validated
        reason = "unknown strategy"

    if not resolved and field["has_default"]:
        winner, wlabel, resolved = field["default"], "", True
        reason = f"{reason}; default applied" if reason else "default applied"
    return resolved, winner, wlabel, _clean_str(reason, max_chars, flags)


# --------------------------------------------------------------------------- #
# core reconciliation
# --------------------------------------------------------------------------- #
def execute_merge(
    *,
    state_json=None,
    op="merge",
    branches=None,
    fields=None,
    strategy=_DEFAULT_STRATEGY,
    success_statuses=_DEFAULT_SUCCESS_STATUSES,
    snapshot=None,
    name="",
    max_branches=_DEFAULT_MAX_BRANCHES,
    max_fields=_DEFAULT_MAX_FIELDS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    flags = {"truncated": False}
    agent_id = _clean_str(agent_id, 64, flags)
    state = (_seed_state(state_json) if not _empty(state_json)
             else {"snapshots": {}, "current": ""})
    name = _clean_str(name, 80, flags)
    op = op if isinstance(op, str) else ""
    if op not in _VALID_OPS:
        return _done(op, name, False, f"Invalid op {op!r}; expected one of {list(_VALID_OPS)}.",
                     state, flags, agent_id)

    parsed = {}
    for key, value, default in (
        ("max_branches", max_branches, _DEFAULT_MAX_BRANCHES),
        ("max_fields", max_fields, _DEFAULT_MAX_FIELDS),
        ("max_chars", max_chars, _DEFAULT_MAX_CHARS),
        ("timeout_seconds", timeout_seconds, _DEFAULT_TIMEOUT),
    ):
        n = _parse_int(value)
        if n is None:
            return _done(op, name, False, f"{key} must be an integer.", state, flags, agent_id)
        parsed[key] = n
    max_branches = _clamp_int(parsed["max_branches"], _DEFAULT_MAX_BRANCHES, 1, _HARD_MAX_BRANCHES)
    max_fields = _clamp_int(parsed["max_fields"], _DEFAULT_MAX_FIELDS, 1, _HARD_MAX_FIELDS)
    max_chars = _clamp_int(parsed["max_chars"], _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(parsed["timeout_seconds"], _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    deadline = time.monotonic() + timeout_seconds
    strategy = _clean_str(strategy, 24, flags).lower() or _DEFAULT_STRATEGY
    if strategy not in _VALID_STRATEGIES:
        strategy = _DEFAULT_STRATEGY
    success_statuses = _clean_str(success_statuses, 200, flags) or _DEFAULT_SUCCESS_STATUSES

    def compute(branches_raw, fields_raw, default_strategy, statuses_raw):
        clean_branches, tr, err = _clean_branches(branches_raw, max_branches, flags)
        flags["truncated"] = flags["truncated"] or tr
        if err:
            return None, err
        if not clean_branches:
            return None, "branches_json must contain at least one branch."

        ok_statuses = {s.strip().lower() for s in statuses_raw.split(",") if s.strip()}
        successful, failed_labels = [], []
        for b in clean_branches:
            if b["status"] in ok_statuses or b["status"] == "":
                successful.append(b)
            else:
                failed_labels.append(b["label"])

        clean_fields, tr, err = _clean_fields(fields_raw, max_fields, flags, default_strategy)
        flags["truncated"] = flags["truncated"] or tr
        if err:
            return None, err
        if not clean_fields:
            clean_fields = _autodetect_fields(successful, max_fields, flags, default_strategy)
        if not clean_fields:
            return None, "no fields to reconcile (branches carried no result keys)."

        merged = {}
        conflicts = []
        unresolved = []
        resolved_count = 0
        for field in clean_fields:
            if time.monotonic() > deadline:
                flags["truncated"] = True
                break
            values = _field_values(field, successful)
            if not values and not field["has_default"] and not field["required"]:
                continue
            resolved, winner, wlabel, reason = _resolve_field(field, values, max_chars, flags)
            if len(_distinct(values)) > 1:
                row = {
                    "field": field["name"],
                    "values": [{"label": v["label"], "value": v["value"]} for v in values[:max_branches]],
                    "strategy": field["strategy"],
                    "resolved": resolved,
                    "reason": reason,
                }
                if resolved:
                    row["winner_label"] = wlabel
                    resolved_count += 1
                conflicts.append(row)
            if resolved:
                merged[field["name"]] = winner
            else:
                unresolved.append(field["name"])

        ready = len(successful) >= 1 and not unresolved
        merged_json = _json_line(merged, max(max_chars * 4, 400), flags)
        scalars = {k: v for k, v in merged.items() if not isinstance(v, (list, dict))}
        card_hint = _json_line(
            {"op": "capture", "name": name or "merged", "value": scalars},
            max(max_chars * 6, 300), flags,
        )
        bridge_hint = _json_line(
            {"op": "map", "source_json": merged,
             "mapping_json": [{"target": k, "source_path": k} for k in merged]},
            max(max_chars * 6, 300), flags,
        )
        looks_like_claims = any(_CLAIM_TOKEN_RE.search(str(k)) for k in merged)
        if looks_like_claims:
            downstream = {"op": "init", "title": "Merged branch results",
                          "claims": [{"text": f"{k}: {v}", "source_ids": []}
                                     for k, v in merged.items()]}
        else:
            downstream = {"op": "score",
                          "results": {"branch_merge": {"ready": ready}}}
        downstream_hint = _json_line(downstream, max(max_chars * 6, 300), flags)

        if not conflicts:
            report = f"All {len(successful)} successful branch(es) agree on {len(merged)} field(s)."
        elif unresolved:
            report = (f"{len(conflicts)} conflict(s); unresolved: {', '.join(unresolved)} "
                      f"— no winner fabricated.")
        else:
            report = f"{len(conflicts)} conflict(s) resolved by strategy; {len(merged)} value(s) merged."
        report = _clean_str(report, max(max_chars * 2, 200), flags)

        state["last"] = {
            "snapshot_name": name, "ready": ready,
            "branch_count": len(clean_branches), "success_count": len(successful),
            "conflicts": len(conflicts), "unresolved": unresolved, "report": report,
        }
        return {
            "branch_count": len(clean_branches),
            "success_count": len(successful),
            "field_count": len(clean_fields),
            "conflict_count": len(conflicts),
            "resolved_count": resolved_count,
            "ready": ready,
            "merged_json": merged_json,
            "conflicts": conflicts,
            "unresolved": unresolved,
            "failed_labels": failed_labels[:max_branches],
            "card_hint": card_hint,
            "bridge_hint": bridge_hint,
            "downstream_hint": downstream_hint,
            "report": report,
        }, None

    if op == "clear":
        state = {"snapshots": {}, "current": ""}
        return _done(op, name, True, "", state, flags, agent_id,
                     extra={"report": "Cleared all branch_merge snapshots."})

    if op == "list":
        rows = []
        for key, snap in state["snapshots"].items():
            count = len(_as_list(snap.get("branches")) or [])
            rows.append({"label": key, "count": count})
            if len(rows) >= max_fields:
                flags["truncated"] = True
                break
        summary = f"{len(state['snapshots'])} snapshot(s) stored; current={state.get('current') or '-'}."
        return _done(op, name, True, "", state, flags, agent_id,
                     extra={"report": _clean_str(summary, max_chars, flags), "rows": rows})

    if op == "set":
        snap = {"branches": branches, "fields": fields,
                "strategy": strategy, "success_statuses": success_statuses}
        if not _empty(snapshot):
            overlay = _parse_value(snapshot)
            if not isinstance(overlay, dict):
                return _done(op, name, False, "snapshot must be a JSON object.",
                             state, flags, agent_id)
            for key in snap:
                if key in overlay:
                    snap[key] = overlay[key]
            if not name and overlay.get("name"):
                name = _clean_str(overlay.get("name"), 80, flags)
        if not name:
            name = "current"
        state["snapshots"][name] = snap
        state["current"] = name
        count = len(_as_list(snap.get("branches")) or [])
        return _done(op, name, True, "", state, flags, agent_id, extra={
            "report": _clean_str(f"Stored snapshot '{name}' with {count} branch(es).", max_chars, flags),
        })

    if op == "run":
        key = name or state.get("current") or ""
        snap = state["snapshots"].get(key)
        if snap is None:
            return _done(op, name, False, f"No stored snapshot {key!r}; use op=set first.",
                         state, flags, agent_id)
        extra, err = compute(
            snap.get("branches"), snap.get("fields"),
            snap.get("strategy") or strategy, snap.get("success_statuses") or success_statuses,
        )
        if err:
            return _done(op, name, False, err, state, flags, agent_id)
        extra["snapshot_name"] = key
        return _done(op, name, True, "", state, flags, agent_id, extra=extra)

    # op == "merge": compute from supplied data.
    extra, err = compute(branches, fields, strategy, success_statuses)
    if err:
        return _done(op, name, False, err, state, flags, agent_id)
    return _done(op, name, True, "", state, flags, agent_id, extra=extra)


def _done(op, name, ok, err, state, flags, agent_id, extra=None) -> dict:
    result = {
        "success": ok,
        "op": op,
        "snapshot_name": name if op in ("set", "run") else "",
        "branch_count": 0,
        "success_count": 0,
        "field_count": 0,
        "conflict_count": 0,
        "resolved_count": 0,
        "ready": False,
        "merged_json": "{}",
        "conflicts": [],
        "unresolved": [],
        "failed_labels": [],
        "card_hint": "",
        "bridge_hint": "",
        "downstream_hint": "",
        "truncated": flags["truncated"],
        "error": err,
        "agent_id": agent_id,
        "state_json": _state_str(state),
    }
    if extra:
        result.update(extra)
    result["past_action_summary"] = (
        f"branch_merge: {op} -> branches={result.get('branch_count', 0)} "
        f"fields={result.get('field_count', 0)} conflicts={result.get('conflict_count', 0)} "
        f"resolved={result.get('resolved_count', 0)} "
        f"ready={'yes' if result.get('ready') else 'no'}"
    ) if ok else f"branch_merge failed: {err}"
    return result


# --------------------------------------------------------------------------- #
# interface + handler
# --------------------------------------------------------------------------- #
def generate_branch_merge_interface(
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
        lines = [
            f"  Branches: {r.get('branch_count', 0)}  OK: {r.get('success_count', 0)}  "
            f"Fields: {r.get('field_count', 0)}  Conflicts: {r.get('conflict_count', 0)}  "
            f"Resolved: {r.get('resolved_count', 0)}  "
            f"Ready: {'yes' if r.get('ready') else 'no'}"
        ]
        for row in r.get("conflicts", [])[:16]:
            if not isinstance(row, dict):
                continue
            winner = row.get("winner_label") or ("default" if row.get("resolved") else "-")
            lines.append(
                f"  {row.get('field', '?')} {row.get('strategy', '?')} -> {winner} "
                f"({'resolved' if row.get('resolved') else 'UNRESOLVED'}) {row.get('reason', '')}"
            )
        if r.get("unresolved"):
            lines.append("  Unresolved: " + ", ".join(str(x) for x in r["unresolved"]))
        if r.get("report"):
            lines.append("  " + _clean_str(r.get("report"), 300))
        if r.get("downstream_hint"):
            lines.append("  Next: " + _clean_str(r.get("downstream_hint"), 400))
        for row in r.get("rows", [])[:16]:
            if isinstance(row, dict) and "label" in row:
                lines.append(f"  - {row.get('label')}: {row.get('count', '')}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "branch_merge", tab_label, request_lines,
        res if res else None, success_lines,
        'Not executed yet. Execute with {"branches_json":[{label,status,result}]}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class BranchMergeHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_branch_merge_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "branch_merge") or {}
            except Exception:
                config = {}
        if not isinstance(config, dict):
            config = {}

        state = params.get("state_json")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "branch_merge" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("state_json")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_merge(
            state_json=state,
            op=params.get("op", "merge") or "merge",
            branches=params.get("branches_json"),
            fields=params.get("fields_json"),
            strategy=params.get("strategy", config.get("strategy", _DEFAULT_STRATEGY)),
            success_statuses=params.get(
                "success_statuses", _DEFAULT_SUCCESS_STATUSES),
            snapshot=params.get("snapshot"),
            name=params.get("name", ""),
            max_branches=params.get("max_branches", config.get("max_branches", _DEFAULT_MAX_BRANCHES)),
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
                "app_id": "branch_merge",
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
            return result.get("past_action_summary") or "branch_merge ran"
        return f"branch_merge failed: {result.get('error', 'unknown error')}"


# --------------------------------------------------------------------------- #
# read-only live-tab fallback (duck-typed; mirrors replan/handoff_card pattern)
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
