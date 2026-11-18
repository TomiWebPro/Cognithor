"""Per-agent tab-state checkpoint/resume ledger for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
A named run stores {steps, completed, cards, updated_turn}; `resume` diffs the
completed set against the step list and emits the first uncompleted step as a
ready-to-paste open_app sketch. The ledger is a compact JSON string kept in this
app's own tab and echoed via _update_tabs (issue #115: no module global).
Deterministic, stdlib only, no I/O, no mutation of another tab.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_RUNS = 12
_HARD_MAX_RUNS = 30
_DEFAULT_MAX_STEPS = 60
_HARD_MAX_STEPS = 100
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("save", "list", "get", "resume", "clear")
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
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _parse_array(raw, field: str):
    """Return (list, error). Missing/empty is an empty list."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return [], ""
    if isinstance(raw, list):
        return raw, ""
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return [], f"{field} must be a JSON array."
        if not isinstance(parsed, list):
            return [], f"{field} must be a JSON array."
        return parsed, ""
    return [], f"{field} must be a JSON array."


def _parse_object(raw, field: str):
    """Return (dict|None, error). Missing/empty is {}."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {}, ""
    if isinstance(raw, dict):
        return dict(raw), ""
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None, f"{field} must be a JSON object."
        if not isinstance(parsed, dict):
            return None, f"{field} must be a JSON object."
        return parsed, ""
    return None, f"{field} must be a JSON object."


def _seed_state(value):
    """Parse a runs_state seed into {turn, runs} (explicit seed always wins)."""
    if isinstance(value, str):
        if not value.strip():
            return {"turn": 0, "runs": {}}
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {"turn": 0, "runs": {}}
    if not isinstance(value, dict):
        return {"turn": 0, "runs": {}}
    raw_runs = value.get("runs", {}) if "runs" in value else value
    turn = _clamp_int(value.get("turn", 0), 0, 0, 10 ** 9) if "turn" in value else 0
    if not isinstance(raw_runs, dict):
        return {"turn": turn, "runs": {}}
    runs = {}
    for run_id, rec in list(raw_runs.items())[:_HARD_MAX_RUNS]:
        if not isinstance(rec, dict):
            continue
        key = _clean_str(run_id, 80)
        if not key:
            continue
        runs[key] = {
            "steps": rec.get("steps") if isinstance(rec.get("steps"), list) else [],
            "completed": [str(x) for x in (rec.get("completed") or [])][:_HARD_MAX_STEPS],
            "cards": rec.get("cards") if isinstance(rec.get("cards"), dict) else {},
            "updated_turn": _clamp_int(rec.get("updated_turn", 0), 0, 0, 10 ** 9),
        }
    return {"turn": turn, "runs": runs}


def _state_str(state: dict) -> str:
    return _json_line(state, 24000)


def _step_id(step, index: int, max_chars: int) -> str:
    if isinstance(step, str):
        return _clean_str(step, max_chars)
    if isinstance(step, dict):
        if step.get("id"):
            return _clean_str(step["id"], max_chars)
        label = _clean_str(step.get("tab_label", ""), max_chars)
        app = _clean_str(step.get("app_id", ""), max_chars)
        return label or app or f"step_{index}"
    return f"step_{index}"


def _normalize_steps(raw, max_chars: int, max_steps: int):
    """Return (normalized steps, truncated)."""
    out = []
    truncated = len(raw) > max_steps
    for idx, item in enumerate(raw[:max_steps]):
        if isinstance(item, str):
            app = _clean_str(item, max_chars)
            if not app:
                truncated = True
                continue
            out.append({"id": app, "app_id": app, "params": {}, "tab_label": ""})
            continue
        if isinstance(item, dict):
            app = _clean_str(item.get("app_id", ""), max_chars)
            label = _clean_str(item.get("tab_label", ""), max_chars)
            sid = label or app or f"step_{idx}"
            params = item.get("params") if isinstance(item.get("params"), dict) else {}
            capped_params = {}
            for k, v in list(params.items())[:16]:
                key = _clean_str(k, 64)
                if key:
                    capped_params[key] = _clean_str(v, max_chars)
            if len(params) > 16:
                truncated = True
            out.append({"id": sid, "app_id": app or sid, "params": capped_params, "tab_label": label})
            continue
        truncated = True
    return out, truncated


def _resolve_completed(raw, steps, max_steps: int):
    """Return (ids, error). Entries may be step ids or 0-based indices."""
    ids = []
    known = {s["id"] for s in steps}
    for entry in raw[:max_steps]:
        if isinstance(entry, bool):
            return [], f"completed entry {entry!r} is not a step id or index."
        if isinstance(entry, int):
            if 0 <= entry < len(steps):
                value = steps[entry]["id"]
            else:
                return [], f"completed index {entry} is out of range."
        else:
            text = _clean_str(entry, 120)
            if text.isdigit():
                idx = int(text)
                if 0 <= idx < len(steps):
                    value = steps[idx]["id"]
                else:
                    return [], f"completed index {text} is out of range."
            else:
                value = text
        if value not in known:
            return [], f"completed entry {value!r} is not in steps."
        if value not in ids:
            ids.append(value)
    return ids, ""


def _sketch(step: dict, key: str, max_chars: int) -> str:
    return _json_line({key: step.get("app_id", ""), "params": step.get("params", {})}, max_chars)


def execute_run_checkpoint(
    *,
    runs_state=None,
    op="resume",
    run_id="default",
    steps_json=None,
    completed_json=None,
    cards_json=None,
    max_runs=_DEFAULT_MAX_RUNS,
    max_steps=_DEFAULT_MAX_STEPS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_runs = _clamp_int(max_runs, _DEFAULT_MAX_RUNS, 1, _HARD_MAX_RUNS)
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    invalid_op = op not in _VALID_OPS
    op = op if not invalid_op else "resume"
    run_id = _clean_str(run_id, 80)
    if op != "clear" and not run_id:
        run_id = "default"
    state = _seed_state(runs_state)
    runs = state["runs"]
    truncated = False
    deadline = time.monotonic() + timeout_seconds

    def done(ok, err="", *, rows=None, cards=None, steps=None, completed=None,
             next_step="", resume_hint="", total=0, done_n=0, remaining=0):
        result = {
            "success": ok,
            "op": op,
            "run_id": run_id,
            "runs": rows or [],
            "total_steps": total,
            "done_steps": done_n,
            "remaining_steps": remaining,
            "completed": completed or [],
            "next_step": next_step,
            "resume_hint": resume_hint,
            "cards": cards or "",
            "truncated": truncated,
            "error": err,
            "agent_id": _clean_str(agent_id, 64),
            "runs_state": _state_str(state),
            "_steps": steps or [],
            "past_action_summary": (
                f"run_checkpoint: {run_id} steps={total} done={done_n} remaining={remaining}"
            ) if ok else f"run_checkpoint failed: {err}",
        }
        return result

    if invalid_op:
        return done(False, "Unknown op; use save|list|get|resume|clear.")

    if op == "clear":
        if run_id:
            runs.pop(run_id, None)
        else:
            runs = {}
        return done(True)

    if op == "list":
        rows = []
        for key, rec in list(runs.items())[:max_runs]:
            if time.monotonic() > deadline:
                truncated = True
                break
            rec_steps = rec.get("steps", [])
            done_ids = set(rec.get("completed", []))
            rows.append({
                "run_id": key,
                "total": len(rec_steps),
                "done": len([s for s in rec_steps if _step_id(s, 0, max_chars) in done_ids]),
                "remaining": len([s for s in rec_steps if _step_id(s, 0, max_chars) not in done_ids]),
                "updated_turn": rec.get("updated_turn", 0),
            })
        if len(runs) > len(rows):
            truncated = True
        return done(True, rows=rows)

    if op == "get":
        rec = runs.get(run_id)
        if rec is None:
            return done(False, f"Unknown run '{run_id}'.")
        rec_steps, _ = _normalize_steps(rec.get("steps", []), max_chars, max_steps)
        done_ids = set(rec.get("completed", []))
        remaining_steps = [s for s in rec_steps if s["id"] not in done_ids]
        completed_out = [s for s in rec_steps if s["id"] in done_ids]
        if len(rec_steps) > max_steps:
            truncated = True
        return done(
            True,
            cards=_json_line(rec.get("cards", {}), max_chars * 20),
            steps=rec_steps,
            completed=[s["id"] for s in completed_out][:max_steps],
            total=len(rec_steps),
            done_n=len(completed_out),
            remaining=len(remaining_steps),
            next_step=_sketch(remaining_steps[0], "app_id", max_chars) if remaining_steps else "",
            resume_hint=(
                _sketch(remaining_steps[0], "open_app", max_chars) if remaining_steps
                else f"Run '{run_id}' complete — all {len(rec_steps)} steps done."
            ),
        )

    if op == "save":
        raw_steps, err = _parse_array(steps_json, "steps_json")
        if err:
            return done(False, err)
        steps, t_steps = _normalize_steps(raw_steps, max_chars, max_steps)
        truncated = truncated or t_steps
        raw_done, err = _parse_array(completed_json, "completed_json")
        if err:
            return done(False, err)
        completed, err = _resolve_completed(raw_done, steps, max_steps)
        if err:
            return done(False, err)
        cards, err = _parse_object(cards_json, "cards_json")
        if err:
            return done(False, err)
        if len(cards) > 40:
            cards = dict(list(cards.items())[:40])
            truncated = True
        state["turn"] = state.get("turn", 0) + 1
        turns = state["turn"]
        if run_id not in runs and len(runs) >= max_runs:
            oldest = next(iter(runs))
            runs.pop(oldest, None)
            truncated = True
        runs[run_id] = {
            "steps": [{"id": s["id"], "app_id": s["app_id"], "params": s["params"],
                       "tab_label": s["tab_label"]} for s in steps],
            "completed": completed,
            "cards": cards,
            "updated_turn": turns,
        }
        return done(
            True,
            cards=_json_line(cards, max_chars * 20),
            steps=steps,
            completed=completed[:max_steps],
            total=len(steps),
            done_n=len(completed),
            remaining=len(steps) - len(completed),
        )

    # op == "resume"
    if steps_json is not None and str(steps_json).strip():
        raw_steps, err = _parse_array(steps_json, "steps_json")
        if err:
            return done(False, err)
        steps, t_steps = _normalize_steps(raw_steps, max_chars, max_steps)
        truncated = truncated or t_steps
        completed = []
        cards = {}
    else:
        rec = runs.get(run_id)
        if rec is None:
            return done(False, f"No saved run '{run_id}'; save it first or pass steps_json.")
        steps, t_steps = _normalize_steps(rec.get("steps", []), max_chars, max_steps)
        truncated = truncated or t_steps
        completed = [str(x) for x in rec.get("completed", [])]
        cards = rec.get("cards", {})
    done_ids = set(completed)
    remaining_steps = []
    for step in steps:
        if time.monotonic() > deadline:
            truncated = True
            break
        if step["id"] not in done_ids:
            remaining_steps.append(step)
    completed_out = [s for s in steps if s["id"] in done_ids]
    nxt = remaining_steps[0] if remaining_steps else None
    hint = (
        _sketch(nxt, "open_app", max_chars) if nxt
        else f"Run '{run_id}' complete — all {len(steps)} steps done."
    )
    return done(
        True,
        cards=_json_line(cards, max_chars * 20),
        steps=steps,
        completed=[s["id"] for s in completed_out][:max_steps],
        next_step=_sketch(nxt, "app_id", max_chars) if nxt else "",
        resume_hint=hint,
        total=len(steps),
        done_n=len(completed_out),
        remaining=len(remaining_steps),
    )


def generate_run_checkpoint_interface(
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
    request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op') or 'resume', 24)}")
    request_lines.append(f"  Run: {_clean_str(params.get('run_id') or res.get('run_id') or 'default', 60)}")

    def success_lines(r: dict):
        lines = [
            f"  Run: {_clean_str(r.get('run_id'), 60)}  Steps: {r.get('total_steps', 0)}  "
            f"Done: {r.get('done_steps', 0)}  Remaining: {r.get('remaining_steps', 0)}",
        ]
        completed = r.get("completed", [])
        lines.append(
            "  Completed: " + (", ".join(str(x) for x in completed[:6]) if completed else "(none)")
        )
        for row in r.get("runs", [])[:8]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  {row.get('run_id')}: {row.get('done', 0)}/{row.get('total', 0)} done, "
                f"{row.get('remaining', 0)} left (turn {row.get('updated_turn', 0)})"
            )
        if r.get("next_step"):
            lines.append(f"  Next: {_clean_str(r.get('next_step'), 300)}")
        if r.get("resume_hint"):
            lines.append(f"  Resume: {_clean_str(r.get('resume_hint'), 300)}")
        if r.get("cards"):
            lines.append(f"  Cards: {_clean_str(r.get('cards'), 300)}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "run_checkpoint",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op":"save","run_id":"r1","steps_json":"[{\\"app_id\\":\\"web_search\\"},{\\"app_id\\":\\"fetch_url\\"}]","completed_json":"[\\"web_search\\"]"} then {"op":"resume","run_id":"r1"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class RunCheckpointHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_run_checkpoint_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "run_checkpoint") or {}
            except Exception:
                config = {}
        if not isinstance(config, dict):
            config = {}

        state = params.get("runs_state")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "run_checkpoint" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("runs_state")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_run_checkpoint(
            runs_state=state,
            op=params.get("op", "resume") or "resume",
            run_id=params.get("run_id"),
            steps_json=params.get("steps_json"),
            completed_json=params.get("completed_json"),
            cards_json=params.get("cards_json"),
            max_runs=params.get("max_runs", config.get("max_runs", _DEFAULT_MAX_RUNS)),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k not in ("runs_state",)
            }
            result["_update_tabs"] = [{
                "app_id": "run_checkpoint",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "runs_state": result.get("runs_state", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "run_checkpoint ran"
        return f"run_checkpoint failed: {result.get('error', 'unknown error')}"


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
