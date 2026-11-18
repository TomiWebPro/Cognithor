"""Deterministic offline adaptive mid-run replanner for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`plan` aligns a run trace to the original plan, classifies each step, keeps
completed work, retains or catalog-replaces failed steps, preserves the declared
produces/consumes dependency order and emits a fresh remaining-step list with
coverage gaps and ready-to-paste plan_validate / workflow / run_checkpoint /
goal_gate handoffs. `set`/`run`/`list`/`clear` manage named snapshots.

Snapshots + the last report live in this app's own tab via ``_update_tabs`` —
the tab is the single source of truth (issue #115), so no process-global dict is
used. It only reasons over supplied plan/trace data and emits params — it never
opens, runs or mutates another tab; no network/filesystem/shell I/O. Absence of
evidence is never a guessed criterion pass.
"""
from __future__ import annotations

import heapq
import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_STEPS = 20
_HARD_MAX_STEPS = 50
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 50
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 500
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("plan", "set", "run", "list", "clear")
_OK_STATUSES = frozenset({
    "completed_ok", "completed", "complete", "done", "success", "succeeded",
    "passed", "pass", "ok", "true",
})
_FAIL_STATUSES = frozenset({
    "failed", "fail", "error", "errored", "failure", "blocked", "aborted",
})
_SKIP_STATUSES = frozenset({"skipped", "skip", "ignored", "omitted"})
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "this", "that", "into", "after",
    "before", "are", "was", "were", "has", "have", "had", "not", "but",
    "its", "their", "our", "your", "you", "all", "any", "out", "also",
})
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_TOKEN_REF_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.\-]+)")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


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


def _tokens(text) -> set[str]:
    if text is None:
        return set()
    return {
        t for t in _TOKEN_RE.findall(str(text).lower())
        if len(t) >= 2 and t not in _STOPWORDS
    }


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


def _as_dict(raw, flags):
    val = _parse_value(raw)
    if val is None or val == "" or val == [] or val == {}:
        return {}
    if not isinstance(val, dict):
        return None
    return val


def _as_list(raw, flags):
    val = _parse_value(raw)
    if val is None or val == "" or val == [] or val == {}:
        return []
    if not isinstance(val, list):
        return None
    return val


def _goal_criteria(raw, max_chars: int, flags: dict):
    """Return (criteria, explicit_links, error)."""
    val = _parse_value(raw)
    if val is None or val == "" or val == [] or val == {}:
        return [], {}, "goal must be a non-empty JSON object, list, or free text."
    links: dict[str, list[str]] = {}

    def add_links(obj):
        lk = obj.get("links") or obj.get("criteria_links") or {}
        if not isinstance(lk, dict):
            return
        for k, v in lk.items():
            key = _clean_str(k, 64, flags)
            if not key:
                continue
            if isinstance(v, str):
                v = [v]
            if isinstance(v, list):
                cleaned = [_clean_str(x, 80, flags) for x in v]
                links[key] = [x for x in cleaned if x]

    if isinstance(val, dict):
        add_links(val)
        rawc = val.get("criteria")
        if isinstance(rawc, list) and rawc:
            criteria = []
            for c in rawc:
                if isinstance(c, dict):
                    cid = _clean_str(c.get("id") or c.get("name"), 64, flags)
                    label = _clean_str(
                        c.get("label") or c.get("text") or c.get("description") or cid,
                        max_chars, flags,
                    )
                    steps = c.get("steps") or c.get("links") or c.get("step_ids")
                else:
                    cid = _clean_str(c, 64, flags)
                    label = cid
                    steps = None
                if not cid:
                    flags["truncated"] = True
                    continue
                if isinstance(steps, str):
                    steps = [steps]
                if isinstance(steps, list) and steps:
                    cleaned = [_clean_str(x, 80, flags) for x in steps]
                    links[cid] = [x for x in cleaned if x]
                criteria.append({"id": cid, "label": label})
            if not criteria:
                return [], {}, "goal criteria must include at least one item with an id."
            return criteria, links, None
        text = _clean_str(val.get("text") or val.get("name") or val.get("id"), max_chars, flags)
        if not text:
            return [], {}, "goal object needs a non-empty 'criteria' or 'text'."
        return [{"id": "goal", "label": text}], links, None
    if isinstance(val, list):
        criteria = []
        for c in val:
            if isinstance(c, dict):
                cid = _clean_str(c.get("id") or c.get("name"), 64, flags)
                label = _clean_str(c.get("label") or c.get("text") or cid, max_chars, flags)
            else:
                cid = _clean_str(c, 64, flags)
                label = cid
            if cid:
                criteria.append({"id": cid, "label": label})
        if not criteria:
            return [], {}, "goal criteria list is empty."
        return criteria, links, None
    if isinstance(val, str):
        text = _clean_str(val, max_chars, flags)
        if not text:
            return [], {}, "goal text is empty."
        return [{"id": "goal", "label": text}], links, None
    return [], {}, "goal must be a JSON object, list, or free text."


def _clean_plan(raw, max_steps: int, flags: dict):
    if isinstance(raw, dict):
        raw = raw.get("steps")
    if raw is None or raw == "" or raw == [] or raw == {}:
        return [], False, None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return [], False, "plan must be a JSON list of steps."
    if not isinstance(raw, list):
        return [], False, "plan must be a JSON list of steps."
    out = []
    truncated = False
    for rec in raw:
        if len(out) >= max_steps:
            truncated = True
            break
        if not isinstance(rec, dict):
            truncated = True
            continue
        label = _clean_str(rec.get("label") or rec.get("step") or rec.get("name"), 80, flags)
        if not label:
            truncated = True
            continue
        app_id = _clean_str(rec.get("app_id") or rec.get("app"), 64, flags)

        def name_list(value):
            if isinstance(value, str):
                value = [value]
            if isinstance(value, dict):
                value = list(value.keys())
            if not isinstance(value, list):
                return []
            cleaned = [_clean_str(x, 80, flags) for x in value]
            return [x for x in cleaned if x]

        produces = name_list(rec.get("produces"))
        consumes = name_list(rec.get("consumes"))
        params = rec.get("params")
        if isinstance(params, str):
            try:
                params = json.loads(params)
            except (ValueError, TypeError):
                params = {}
        if params is None:
            params = {}
        if not isinstance(params, dict):
            params = {"value": params}
        try:
            blob = json.dumps(params, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            blob = str(params)
        refs = {m.group(1).split(".")[0].lower() for m in _TOKEN_REF_RE.finditer(blob)}
        refs |= {c.lower() for c in consumes}
        toks = _tokens(label) | _tokens(app_id)
        for p in produces:
            toks |= _tokens(p)
        out.append({
            "label": label, "app_id": app_id, "params": params,
            "produces": produces, "consumes": consumes, "refs": refs, "tokens": toks,
        })
    return out, truncated, None


def _clean_trace(raw, max_steps: int, flags: dict):
    if isinstance(raw, dict):
        raw = raw.get("steps") or raw.get("trace")
    if raw is None or raw == "" or raw == [] or raw == {}:
        return [], False, None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return [], False, "trace must be a JSON list of steps."
    if not isinstance(raw, list):
        return [], False, "trace must be a JSON list of steps."
    out = []
    truncated = False
    for rec in raw:
        if len(out) >= max_steps:
            truncated = True
            break
        if not isinstance(rec, dict):
            truncated = True
            continue
        label = _clean_str(rec.get("label") or rec.get("step") or rec.get("name"), 80, flags)
        if not label:
            truncated = True
            continue
        out.append({
            "label": label,
            "app_id": _clean_str(rec.get("app_id"), 64, flags),
            "status": _clean_str(rec.get("status"), 32, flags).lower(),
            "turn": rec.get("turn"),
            "summary": _clean_str(rec.get("summary"), 120, flags),
        })
    return out, truncated, None


def _clean_map(raw, flags, max_chars: int):
    val = _as_dict(raw, flags)
    if val is None:
        return None
    out = {}
    for k, v in val.items():
        key = _clean_str(k, 80, flags)
        if not key:
            continue
        if isinstance(v, str):
            out[key] = _clean_str(v, max_chars, flags)
        else:
            out[key] = v
    return out


def _clean_catalog(raw, flags, max_chars: int):
    val = _as_list(raw, flags)
    if val is None:
        return None
    out = []
    for d in val:
        if not isinstance(d, dict):
            continue
        app_id = _clean_str(d.get("app_id") or d.get("id"), 64, flags)
        if not app_id:
            continue
        out.append({
            "app_id": app_id,
            "name": _clean_str(d.get("name"), 80, flags),
            "description": _clean_str(d.get("description"), max_chars, flags),
            "dept": _clean_str(d.get("dept"), 32, flags),
        })
    return out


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
        if any(k in value for k in ("goal", "plan", "trace")):
            raw = {"current": value}
            current = "current"
        else:
            raw = {}
    snapshots = {}
    for name, snap in list(raw.items())[:_HARD_MAX_ROWS]:
        key = _clean_str(name, 80)
        if not key or not isinstance(snap, dict):
            continue
        snapshots[key] = {k: snap.get(k) for k in (
            "goal", "plan", "trace", "criteria_status", "cards", "effects", "catalog",
        )}
    if current not in snapshots:
        current = next(iter(snapshots), "")
    return {"snapshots": snapshots, "current": current}


def _state_str(state: dict) -> str:
    return _json_line(state, 20000)


def _topo(entries: list[dict]) -> list[dict]:
    """Stable dependency order using {{label.field}} producer->consumer edges."""
    idx = {e["step"]["label"].lower(): i for i, e in enumerate(entries)}
    indeg = [0] * len(entries)
    adj: list[list[int]] = [[] for _ in entries]
    for i, e in enumerate(entries):
        for ref in e["step"]["refs"]:
            j = idx.get(ref)
            if j is not None and j != i:
                adj[j].append(i)
                indeg[i] += 1
    heap = [i for i, d in enumerate(indeg) if d == 0]
    heapq.heapify(heap)
    out = []
    while heap:
        i = heapq.heappop(heap)
        out.append(entries[i])
        for j in adj[i]:
            indeg[j] -= 1
            if indeg[j] == 0:
                heapq.heappush(heap, j)
    if len(out) < len(entries):
        seen = {id(e) for e in out}
        out.extend(e for e in entries if id(e) not in seen)
    return out


def execute_replan(
    *,
    state_json=None,
    op="plan",
    goal=None,
    plan=None,
    trace=None,
    criteria_status=None,
    cards=None,
    effects=None,
    catalog=None,
    snapshot=None,
    name="",
    preserve_completed=True,
    allow_replace=True,
    max_steps=_DEFAULT_MAX_STEPS,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    flags = {"truncated": False}
    agent_id = _clean_str(agent_id, 64, flags)
    state = _seed_state(state_json) if state_json not in (None, "", {}, []) else {"snapshots": {}, "current": ""}
    name = _clean_str(name, 80, flags)

    def done(ok, err="", extra=None):
        result = {
            "success": ok,
            "op": op,
            "snapshot_name": name if op in ("set", "run") else "",
            "ready": False,
            "plan_count": 0,
            "completed_count": 0,
            "failed_count": 0,
            "retained_count": 0,
            "replacement_count": 0,
            "dropped_count": 0,
            "remaining_steps": "[]",
            "rows": [],
            "replacements": [],
            "gaps": [],
            "rationale": "",
            "next_hint": "",
            "truncated": flags["truncated"],
            "error": err,
            "agent_id": agent_id,
            "state_json": _state_str(state),
            "past_action_summary": (
                f"replan: {op} -> "
                f"steps={(extra or {}).get('plan_count', 0)} "
                f"remaining={len(json.loads((extra or {}).get('remaining_steps', '[]')) or [])} "
                f"replacements={(extra or {}).get('replacement_count', 0)} "
                f"gaps={len((extra or {}).get('gaps', []))} "
                f"ready={(extra or {}).get('ready', False)}"
            ) if ok else f"replan failed: {err}",
        }
        if extra:
            result.update(extra)
        return result

    # Clean validation of op and caps (never crash).
    op = op if isinstance(op, str) else ""
    if op not in _VALID_OPS:
        return done(False, f"Invalid op {op!r}; expected one of {list(_VALID_OPS)}.")
    parsed = {}
    for key, value, default in (
        ("max_steps", max_steps, _DEFAULT_MAX_STEPS),
        ("max_rows", max_rows, _DEFAULT_MAX_ROWS),
        ("max_chars", max_chars, _DEFAULT_MAX_CHARS),
        ("timeout_seconds", timeout_seconds, _DEFAULT_TIMEOUT),
    ):
        n = _parse_int(value)
        if n is None:
            return done(False, f"{key} must be an integer.")
        parsed[key] = n
    max_steps = _clamp_int(parsed["max_steps"], _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_rows = _clamp_int(parsed["max_rows"], _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(parsed["max_chars"], _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(parsed["timeout_seconds"], _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    deadline = time.monotonic() + timeout_seconds
    preserve_completed = _to_bool(preserve_completed, True)
    allow_replace = _to_bool(allow_replace, True)
    cs = lambda value, cap=max_chars: _clean_str(value, cap, flags)

    def compute(goal_raw, plan_raw, trace_raw, status_raw, cards_raw, effects_raw, catalog_raw):
        criteria, explicit, err = _goal_criteria(goal_raw, max_chars, flags)
        if err:
            return None, err
        if len(criteria) > max_rows:
            criteria = criteria[:max_rows]
            flags["truncated"] = True
        plan_steps, tr, err = _clean_plan(plan_raw, max_steps, flags)
        flags["truncated"] = flags["truncated"] or tr
        if err:
            return None, err
        if not plan_steps:
            return None, "plan must contain at least one step."
        trace_rows, tr, err = _clean_trace(trace_raw, max_steps, flags)
        flags["truncated"] = flags["truncated"] or tr
        if err:
            return None, err
        status = _clean_map(status_raw, flags, max_chars)
        if status is None:
            return None, "criteria_status must be a JSON object."
        card_map = _clean_map(cards_raw, flags, max_chars)
        if card_map is None:
            return None, "cards must be a JSON object of produced values."
        eff = _clean_map(effects_raw, flags, max_chars)
        if eff is None:
            return None, "effects must be a JSON object."
        cat = _clean_catalog(catalog_raw, flags, max_chars)
        if cat is None:
            return None, "catalog must be a JSON list of descriptors."
        seeded = {k.lower() for k in card_map}

        by_label = {}
        for row in trace_rows:
            by_label.setdefault(row["label"].lower(), row)
        plan_labels = {s["label"].lower() for s in plan_steps}

        rows = []
        kept = []
        completed = failed = skipped = 0
        for step in plan_steps:
            if time.monotonic() > deadline:
                flags["truncated"] = True
                break
            row = by_label.get(step["label"].lower())
            st = row["status"] if row else ""
            if st in _OK_STATUSES:
                cls = "completed_ok"
                completed += 1
            elif st in _FAIL_STATUSES:
                cls = "failed"
                failed += 1
            elif st in _SKIP_STATUSES:
                cls = "skipped"
                skipped += 1
            else:
                cls = "not_started"
            eff_val = cs(eff.get(step["label"], ""), 40).lower()
            irreversible = eff_val == "irreversible"
            if cls == "completed_ok" and (preserve_completed or irreversible):
                action = "dropped"
                reason = ("completed_ok; preserved as done" if preserve_completed
                          else "irreversible completed effect not re-added")
            else:
                action = "retained"
                reason = {
                    "completed_ok": "preserve_completed=false; replay-safe completion",
                    "failed": "failed in trace; retain for repair",
                    "skipped": "skipped in trace; retain",
                    "not_started": "not started; retain",
                }[cls]
                kept.append({
                    "index": len(kept), "step": step, "status": cls,
                    "action": action, "reason": reason, "new_app_id": step["app_id"],
                })
            rows.append({
                "label": step["label"], "app_id": step["app_id"],
                "status": cls, "action": action, "reason": cs(reason, max_chars),
            })
        # Trace rows with no plan label are completed facts, never silently dropped.
        for row in trace_rows:
            if row["label"].lower() in plan_labels:
                continue
            rows.append({
                "label": row["label"], "app_id": row["app_id"],
                "status": "added", "action": "added",
                "reason": cs("trace-only step kept as a completed fact", max_chars),
            })

        # Catalog replacement for failed steps whose unmet criteria they cover.
        replacements = []
        irrev_app_ids = {
            s["app_id"].lower() for s in plan_steps
            if by_label.get(s["label"].lower(), {}).get("status", "") in _OK_STATUSES
            and cs(eff.get(s["label"], ""), 40).lower() == "irreversible"
        }
        for entry in kept:
            if entry["status"] != "failed" or not allow_replace or not cat:
                continue
            if time.monotonic() > deadline:
                flags["truncated"] = True
                break
            step = entry["step"]
            need = set()
            for criterion in criteria:
                if str(status.get(criterion["id"], "")).lower() == "satisfied":
                    continue
                ctoks = _tokens(criterion["label"])
                if not ctoks:
                    continue
                explicit_labels = {x.lower() for x in explicit.get(criterion["id"], [])}
                if step["label"].lower() in explicit_labels or (ctoks & step["tokens"]):
                    need |= ctoks
            if not need:
                continue
            best = None
            best_score = 0
            for d in cat:
                if time.monotonic() > deadline:
                    flags["truncated"] = True
                    break
                if d["app_id"].lower() == step["app_id"].lower():
                    continue
                if d["app_id"].lower() in irrev_app_ids:
                    continue
                dtok = (_tokens(d["app_id"]) | _tokens(d["name"])
                        | _tokens(d["description"]) | _tokens(d["dept"]))
                score = len(need & dtok)
                if score > best_score:
                    best, best_score = d, score
            if best is not None and best_score >= 1:
                covered = sorted(need & _tokens(" ".join(
                    [best["app_id"], best["name"], best["description"], best["dept"]]
                )))
                reason = cs(
                    f"catalog app covers gap tokens: {', '.join(covered)}", max_chars,
                )
                replacements.append({
                    "failed_step": step["label"],
                    "new_app_id": best["app_id"],
                    "reason": reason,
                })
                entry["new_app_id"] = best["app_id"]
                entry["action"] = "replaced"
                for row in rows:
                    if row["label"] == step["label"]:
                        row["action"] = "replaced"
                        row["reason"] = reason
                        break

        # Stable dependency order over the kept steps.
        ordered = _topo(kept)
        remaining = []
        for entry in ordered:
            step = entry["step"]
            item = {
                "label": step["label"],
                "app_id": entry["new_app_id"] or step["app_id"],
                "params": step["params"],
            }
            if step["produces"]:
                item["produces"] = step["produces"]
            if step["consumes"]:
                item["consumes"] = step["consumes"]
            remaining.append(item)

        # Goal coverage — absence is never a guessed pass.
        remaining_labels = {d["label"].lower() for d in remaining}
        remaining_tokens = set()
        for entry in ordered:
            remaining_tokens |= entry["step"]["tokens"]
            remaining_tokens |= _tokens(entry["new_app_id"])
        gaps = []
        for criterion in criteria:
            if time.monotonic() > deadline:
                flags["truncated"] = True
                break
            cid = criterion["id"]
            if str(status.get(cid, "")).lower() == "satisfied":
                continue
            covered = any(x.lower() in remaining_labels for x in explicit.get(cid, []))
            if not covered and cid.lower() in seeded:
                covered = True
            if not covered and (_tokens(criterion["label"]) & remaining_tokens):
                covered = True
            if not covered:
                gaps.append(cid)

        if len(rows) > max_rows:
            rows = rows[:max_rows]
            flags["truncated"] = True
        if len(replacements) > max_rows:
            replacements = replacements[:max_rows]
            flags["truncated"] = True
        if len(gaps) > max_rows:
            gaps = gaps[:max_rows]
            flags["truncated"] = True

        remaining_json = _json_line(remaining, max(max_chars * 10, 400), flags)
        ready = bool(remaining) and not gaps
        retained_count = sum(1 for e in kept if e["status"] != "completed_ok")
        dropped_count = completed - sum(1 for e in kept if e["status"] == "completed_ok")

        if remaining:
            rationale = cs(
                f"Planned {len(plan_steps)}; completed {completed} "
                f"(dropped {dropped_count}); failed {failed} "
                f"(replaced {len(replacements)}); skipped {skipped}; "
                f"remaining {len(remaining)}; gaps: {', '.join(gaps) if gaps else 'none'}.",
                max(max_chars * 3, 200),
            )
        else:
            rationale = cs(
                "Goal already met: all criteria satisfied and no steps remain; "
                "no replan needed." if not gaps else
                "No remaining steps, but goals are still uncovered: " + ", ".join(gaps),
                max(max_chars * 3, 200),
            )

        obs = {c["id"]: None for c in criteria
               if str(status.get(c["id"], "")).lower() != "satisfied"}
        hints = [
            "plan_validate " + _json_line({"steps": remaining}, max(max_chars * 4, 200), flags),
            "workflow(recipe=custom) " + _json_line(
                {"recipe": "custom", "steps": remaining}, max(max_chars * 4, 200), flags),
            "run_checkpoint.save " + _json_line(
                {"op": "save", "name": name or "current", "steps_json": remaining_json},
                max(max_chars * 4, 200), flags),
            "goal_gate.capture " + _json_line(
                {"op": "capture", "name": name or "current", "observations": obs},
                max(max_chars * 4, 200), flags),
        ]
        next_hint = cs(" | ".join(hints), max(max_chars * 10, 600))

        state["last"] = {
            "snapshot_name": name, "ready": ready,
            "plan_count": len(plan_steps), "remaining": len(remaining),
            "replacements": len(replacements), "gaps": gaps, "rationale": rationale,
        }
        return {
            "ready": ready,
            "plan_count": len(plan_steps),
            "completed_count": completed,
            "failed_count": failed,
            "retained_count": retained_count,
            "replacement_count": len(replacements),
            "dropped_count": dropped_count,
            "remaining_steps": remaining_json,
            "rows": rows,
            "replacements": replacements,
            "gaps": gaps,
            "rationale": rationale,
            "report": rationale,
            "next_hint": next_hint,
        }, None

    if op == "clear":
        state = {"snapshots": {}, "current": ""}
        return done(True, extra={"rationale": "Cleared all replan snapshots.", "report": "Cleared."})

    if op == "list":
        rows = []
        for key, snap in state["snapshots"].items():
            count = len(_clean_plan(snap.get("plan"), _HARD_MAX_STEPS, flags)[0])
            rows.append({
                "label": key, "app_id": "", "status": "stored",
                "action": "list", "reason": cs(f"steps={count}", max_chars),
            })
            if len(rows) >= max_rows:
                flags["truncated"] = True
                break
        summary = (f"{len(state['snapshots'])} snapshot(s) stored; "
                   f"current={state.get('current') or '-'}.")
        return done(True, extra={
            "rows": rows, "rationale": cs(summary, max_chars), "report": cs(summary, max_chars),
        })

    if op == "set":
        snap = {
            "goal": goal, "plan": plan, "trace": trace,
            "criteria_status": criteria_status, "cards": cards,
            "effects": effects, "catalog": catalog,
        }
        if snapshot not in (None, "", {}, []):
            overlay = _parse_value(snapshot)
            if not isinstance(overlay, dict):
                return done(False, "snapshot must be a JSON object.")
            for key in snap:
                if key in overlay:
                    snap[key] = overlay[key]
            if not name and overlay.get("name"):
                name = _clean_str(overlay.get("name"), 80, flags)
        if not name:
            name = "current"
        state["snapshots"][name] = snap
        state["current"] = name
        count = len(_clean_plan(plan, _HARD_MAX_STEPS, flags)[0])
        summary = f"Stored snapshot '{name}' with {count} planned step(s)."
        return done(True, extra={
            "snapshot_name": name, "rationale": cs(summary, max_chars),
            "report": cs(summary, max_chars),
        })

    # op == "run": re-plan a stored snapshot.
    if op == "run":
        key = name or state.get("current") or ""
        snap = state["snapshots"].get(key)
        if snap is None:
            return done(False, f"No stored snapshot {key!r}; use op=set first.")
        name = key
        extra, err = compute(
            snap.get("goal"), snap.get("plan"), snap.get("trace"),
            snap.get("criteria_status"), snap.get("cards"), snap.get("effects"),
            snap.get("catalog"),
        )
        if err:
            return done(False, err)
        extra["snapshot_name"] = key
        return done(True, extra=extra)

    # op == "plan": compute from supplied data.
    extra, err = compute(goal, plan, trace, criteria_status, cards, effects, catalog)
    if err:
        return done(False, err)
    return done(True, extra=extra)


def generate_replan_interface(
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
    if params.get("op") or res.get("op"):
        request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op'), 24)}")

    def success_lines(r: dict):
        lines = [
            f"  Steps: {r.get('plan_count', 0)}  Done: {r.get('completed_count', 0)}  "
            f"Failed: {r.get('failed_count', 0)}  Replacements: {r.get('replacement_count', 0)}  "
            f"Gaps: {len(r.get('gaps', []))}  Ready: {'yes' if r.get('ready') else 'no'}"
        ]
        for row in r.get("rows", [])[:30]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  {row.get('label', '?'):<12} {row.get('status', '?'):<12} -> "
                f"{row.get('action', '?')} ({row.get('reason', '')})"
            )
        for repl in r.get("replacements", [])[:10]:
            if isinstance(repl, dict):
                lines.append(f"  Replace {repl.get('failed_step', '?')} -> {repl.get('new_app_id', '?')}")
        if r.get("gaps"):
            lines.append("  Gaps: " + ", ".join(str(x) for x in r["gaps"]))
        if r.get("rationale") or r.get("report"):
            lines.append("  " + _clean_str(r.get("rationale") or r.get("report"), 300))
        if r.get("next_hint"):
            lines.append("  Next: " + _clean_str(r.get("next_hint"), 600))
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "replan", tab_label, request_lines,
        res if res else None, success_lines,
        'Not executed yet. Run execute with {"goal":"...","plan":[...],"trace":[...]}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class ReplanHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_replan_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "replan") or {}
            except Exception:
                config = {}

        state = params.get("state_json")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "replan" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("state_json")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_replan(
            state_json=state,
            op=params.get("op", "plan") or "plan",
            goal=params.get("goal"),
            plan=params.get("plan"),
            trace=params.get("trace"),
            criteria_status=params.get("criteria_status", "{}"),
            cards=params.get("cards", "{}"),
            effects=params.get("effects", "{}"),
            catalog=params.get("catalog", "[]"),
            snapshot=params.get("snapshot"),
            name=params.get("name", ""),
            preserve_completed=params.get(
                "preserve_completed", config.get("preserve_completed", True)),
            allow_replace=params.get(
                "allow_replace", config.get("allow_replace", True)),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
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
                "app_id": "replan",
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
            return result.get("past_action_summary") or "replan ran"
        return f"replan failed: {result.get('error', 'unknown error')}"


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
    return [_normalise_tab(r, 200) for r in (records or [])]
