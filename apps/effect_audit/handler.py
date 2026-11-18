"""Read-only side-effect classifier and rollback-safety planner for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
A step list is classified against a fixed, documented effect table (overridable
via `effect_table`), producing capped rows, per-effect counts, a replay-safe
verdict, the earliest point-of-no-return and ready-to-paste checkpoints /
recovery / branch params. The last report is echoed into this app's own tab via
`_update_tabs` so the tab is the source of truth (issue #115) - no module global,
no filesystem/network/shell I/O, no execution of any step.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_STEPS = 30
_HARD_MAX_STEPS = 60
_DEFAULT_MAX_ROWS = 30
_HARD_MAX_ROWS = 60
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("audit", "clear")
_VALID_EFFECTS = ("read_only", "guarded_write", "external_effect", "irreversible")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Fixed built-in effect table (matched on "app.op" first, then "app").
_EXTERNAL = {
    "notify.send", "notify.flush", "http_api.call", "feed_reader.poll",
    "reminder.set", "cron_job.add",
}
_IRREVERSIBLE = {
    "git.commit", "write_to_file", "edit_file", "patch_apply.apply", "patch_apply",
}
_CONFIRM_WRITES = {"write_to_file", "edit_file", "patch_apply", "patch_apply.apply"}
_GUARDED = {"python_sandbox.run", "python_sandbox", "terminal.run"}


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


def _parse_steps(raw):
    """Decode a list-or-JSON-string param into a list (or None when malformed)."""
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, list) else None
    if raw is None or raw == "" or raw == []:
        return []
    return None


def _parse_obj(raw):
    """Parse a dict-or-JSON-string param into a dict (empty on malformed/missing)."""
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _classify(app_id: str, op: str, confirm: bool, overrides: dict):
    """Return (effect, reason) for one step; effect is always in _VALID_EFFECTS."""
    app_id = _clean_str(app_id, 64)
    op = _clean_str(op, 64)
    key = f"{app_id}.{op}" if op else app_id
    for candidate in (key, app_id):
        if candidate in overrides:
            effect = overrides[candidate]
            if effect not in _VALID_EFFECTS:
                return None, f"invalid effect_table value for '{candidate}': {effect!r}"
            return effect, f"override: {candidate}"
    if key in _EXTERNAL or app_id in _EXTERNAL:
        return "external_effect", "outbound/scheduled side effect (may duplicate on replay)"
    if key in _IRREVERSIBLE or app_id in _IRREVERSIBLE:
        if (key in _CONFIRM_WRITES or app_id in _CONFIRM_WRITES) and confirm:
            return "guarded_write", "confirm path (dry-run/confirm honored)"
        if key in _CONFIRM_WRITES or app_id in _CONFIRM_WRITES:
            return "irreversible", "durable mutation without confirm (confirm_missing)"
        return "irreversible", "durable mutation with no built-in undo"
    if key in _GUARDED or app_id in _GUARDED:
        return "guarded_write", "bounded/guarded execution"
    return "read_only", "unclassified (no side effects assumed)"


def execute_effect_audit(
    *,
    steps=None,
    effect_table=None,
    op="audit",
    name="audited_run",
    max_steps=_DEFAULT_MAX_STEPS,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_rows = _clamp_int(max_rows, _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op or "audit"
    name = _clean_str(name, 80) or "audited_run"
    agent_id = _clean_str(agent_id, 64)
    deadline = time.monotonic() + timeout_seconds
    truncated = False

    def done(ok, err=""):
        return {
            "success": ok,
            "op": op,
            "step_count": 0,
            "rows": [],
            "counts": {effect: 0 for effect in _VALID_EFFECTS},
            "non_idempotent": [],
            "point_of_no_return": "",
            "replay_safe": True,
            "replay_safe_prefix": [],
            "checkpoint_params": "",
            "recovery_params": "",
            "branch_params": "",
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "past_action_summary": (
                f"effect_audit: {op} -> steps=0 replay_safe=yes"
            ) if ok and op == "clear" else "",
        }

    if op not in _VALID_OPS:
        return done(False, f"Invalid op: {op!r}. Use audit|clear.")
    if op == "clear":
        return done(True)

    raw = _parse_steps(steps)
    if raw is None:
        return done(False, "steps must be a list or a JSON string of a list.")
    if not raw:
        return done(False, "No steps to audit (empty 'steps').")

    overrides_raw = _parse_obj(effect_table)
    overrides = {}
    for key, value in overrides_raw.items():
        overrides[_clean_str(key, 80)] = value
        if value not in _VALID_EFFECTS:
            return done(False, f"invalid effect_table value for '{key}': {value!r}")

    if len(raw) > max_steps:
        raw = raw[:max_steps]
        truncated = True

    rows = []
    labels = set()
    counts = {effect: 0 for effect in _VALID_EFFECTS}
    non_idempotent = []
    point_index = -1

    for index, step in enumerate(raw):
        if time.monotonic() > deadline:
            truncated = True
            break
        if not isinstance(step, dict):
            truncated = True
            continue
        label = _clean_str(step.get("label") or step.get("step") or f"step{index + 1}", 80)
        if not label:
            label = f"step{index + 1}"
        if label in labels:
            return done(False, f"Duplicate step label: {label}.")
        labels.add(label)
        app_id = _clean_str(step.get("app_id"), 64)
        step_op = _clean_str(step.get("op"), 64)
        confirm = step.get("confirm") is True

        effect, reason = _classify(app_id, step_op, confirm, overrides)
        if effect is None:
            return done(False, reason)
        counts[effect] += 1
        idempotent = effect == "read_only" or (effect == "guarded_write" and confirm)
        row = {
            "label": label,
            "app_id": app_id,
            "effect": effect,
            "reason": _clean_str(reason, max_chars),
            "idempotent": idempotent,
            "confirm": confirm,
        }
        if effect in ("external_effect", "irreversible"):
            non_idempotent.append(label)
            if point_index < 0:
                point_index = len(rows)
            row["reason"] = _clean_str(
                row["reason"] + " | effect already applied - do not blind-retry",
                max_chars,
            )
        rows.append(row)

    if not rows:
        return done(False, "No usable steps after validation.")

    if len(rows) > max_rows:
        rows = rows[:max_rows]
        truncated = True

    point_label = rows[point_index]["label"] if 0 <= point_index < len(rows) else ""
    replay_safe = point_index < 0
    prefix = [r["label"] for r in rows[:point_index]] if 0 <= point_index else [r["label"] for r in rows]
    if len(prefix) > max_rows:
        prefix = prefix[:max_rows]
        truncated = True
    if len(non_idempotent) > max_rows:
        non_idempotent = non_idempotent[:max_rows]
        truncated = True

    checkpoint = {"op": "save", "name": name, "steps": raw[:max_steps]}
    if point_label:
        effect_app = rows[point_index]["app_id"]
        recovery = {"op": "define", "app_id": effect_app, "max_attempts": 1, "on_exhaust": "abort"}
    else:
        recovery = {"op": "define", "app_id": rows[0]["app_id"], "max_attempts": 3, "on_exhaust": "abort"}
    branch = {
        "op": "set",
        "name": "past_effect_gate",
        "branches": {
            "effect_done": {
                "app_id": "run_checkpoint",
                "params": {"op": "resume", "name": name},
                "conditions": [{"field": "point_of_no_return_done", "op": "eq", "value": True}],
            },
            "halt": {
                "app_id": "notes",
                "params": {"content": f"Halt: {point_label or 'effect'} not confirmed done"},
            },
        },
        "default_branch": "halt",
    }

    result = {
        "success": True,
        "op": op,
        "step_count": len(rows),
        "rows": rows,
        "counts": counts,
        "non_idempotent": non_idempotent,
        "point_of_no_return": point_label,
        "replay_safe": replay_safe,
        "replay_safe_prefix": prefix,
        "checkpoint_params": _json_line(checkpoint, max_chars * 4),
        "recovery_params": _json_line(recovery, max_chars),
        "branch_params": _json_line(branch, max_chars * 6),
        "truncated": truncated,
        "error": "",
        "agent_id": agent_id,
        "past_action_summary": (
            f"effect_audit: {op} -> steps={len(rows)} ext={counts['external_effect']} "
            f"irr={counts['irreversible']} replay_safe={'yes' if replay_safe else 'no'}"
            + (" (truncated)" if truncated else "")
        ),
    }
    return result


def generate_effect_audit_interface(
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
        request_lines.append(f"  Op: {_clean_str(params.get('op'), 32)}")

    def success_lines(res: dict):
        counts = res.get("counts", {}) or {}
        lines = [
            f"  Steps: {res.get('step_count', 0)}  RO: {counts.get('read_only', 0)}  "
            f"GW: {counts.get('guarded_write', 0)}  EXT: {counts.get('external_effect', 0)}  "
            f"IRR: {counts.get('irreversible', 0)}  "
            f"Replay-safe: {'yes' if res.get('replay_safe') else 'no'}",
            f"  Point of no return: {res.get('point_of_no_return') or '-'}",
        ]
        for row in res.get("rows", [])[:30]:
            if not isinstance(row, dict):
                continue
            mark = "" if row.get("idempotent") else " !non-idempotent"
            lines.append(
                f"  {row.get('effect', '?')} {row.get('label', '?')} "
                f"({row.get('app_id') or '-'}) - {row.get('reason', '')}{mark}"
            )
        if res.get("non_idempotent"):
            lines.append(f"  Non-idempotent: {', '.join(res['non_idempotent'])}")
        if res.get("checkpoint_params"):
            lines.append(f"  Next (run_checkpoint.save): {res['checkpoint_params']}")
        if res.get("recovery_params"):
            lines.append(f"  Next (failure_recovery.define): {res['recovery_params']}")
        if res.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "effect_audit",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op":"audit","steps":[{label,app_id,op,confirm}]}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class EffectAuditHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_effect_audit_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "effect_audit") or {}
            except Exception:
                config = {}

        result = execute_effect_audit(
            steps=params.get("steps"),
            effect_table=params.get("effect_table"),
            op=params.get("op", "audit") or "audit",
            name=params.get("name", "audited_run") or "audited_run",
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_rows=params.get("max_rows", _DEFAULT_MAX_ROWS),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "effect_audit",
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "effect_audit ran"
        return f"effect_audit failed: {result.get('error', 'unknown error')}"
