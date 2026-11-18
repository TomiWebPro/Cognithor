"""Deterministic, read-only dependency-wave planner for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
From a capped step list ({label, app_id?, params?, produces?, consumes?}) plus
an optional top-level produces map, extract {{label.field}} consumption tokens,
build producer->consumer edges, detect cycles and write-write conflicts, assign
Kahn dependency levels and emit parallel-safe workflow fan-out waves with a
serialized list, unresolved tokens, counts, a ready flag and ready-to-paste
workflow + stage_digest params. Stdlib only, tab-state echoed into this app's
own tab via `_update_tabs` (tab-authoritative - no new #115 global). No I/O,
no step execution, no mutation of other tabs.
"""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_STEPS = 30
_HARD_MAX_STEPS = 60
_DEFAULT_MAX_WAVES = 30
_HARD_MAX_WAVES = 60
_DEFAULT_MAX_ROWS = 30
_HARD_MAX_ROWS = 60
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("plan", "clear")
_TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_][A-Za-z0-9_.-]*)\.([A-Za-z0-9_][A-Za-z0-9_.-]*)\s*\}\}")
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


def _parse_list(raw):
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, (list, tuple)) else None
    return None


def _parse_obj(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return None


def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _extract_tokens(text: str, max_rows: int) -> list[tuple[str, str]]:
    out = []
    for match in _TOKEN_RE.finditer(text or ""):
        pair = (match.group(1), match.group(2))
        if pair not in out:
            out.append(pair)
        if len(out) >= max_rows:
            break
    return out


def _levels(deps: dict, labels: list[str]) -> dict:
    """Kahn-style relaxation in input order; cyclic leftovers get a fallback level."""
    levels: dict[str, int] = {}
    for _ in range(len(labels) + 1):
        progress = False
        for label in labels:
            if label in levels:
                continue
            requirements = [d for d in deps[label] if d != label and d in deps]
            if all(d in levels for d in requirements):
                levels[label] = max((levels[d] for d in requirements), default=-1) + 1
                progress = True
        if not progress:
            break
    fallback = max(levels.values(), default=-1) + 1
    for label in labels:
        if label not in levels:
            levels[label] = fallback
    return levels


def _find_cycles(deps: dict, labels: list[str], max_rows: int) -> list[list[str]]:
    """Bounded DFS over dependency edges; returns capped label cycles."""
    color = {label: 0 for label in labels}  # 0 white, 1 gray, 2 black
    cycles: list[list[str]] = []
    budget = max(1, len(labels) * max(1, len(labels))) * 4

    def visit(node: str, stack: list[str]) -> None:
        nonlocal budget
        budget -= 1
        if budget <= 0:
            return
        color[node] = 1
        stack.append(node)
        for dep in deps[node]:
            if dep not in color:
                continue
            if color[dep] == 1:
                idx = stack.index(dep)
                cycle = stack[idx:]
                if cycle not in cycles:
                    cycles.append(cycle)
                    if len(cycles) >= max_rows:
                        break
            elif color[dep] == 0:
                visit(dep, stack)
        stack.pop()
        color[node] = 2

    for label in labels:
        if color[label] == 0 and budget > 0:
            visit(label, [])
        if len(cycles) >= max_rows:
            break
    return cycles


def execute_parallel_planner(
    *,
    steps=None,
    produces=None,
    op="plan",
    max_steps=_DEFAULT_MAX_STEPS,
    max_waves=_DEFAULT_MAX_WAVES,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_waves = _clamp_int(max_waves, _DEFAULT_MAX_WAVES, 1, _HARD_MAX_WAVES)
    max_rows = _clamp_int(max_rows, _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op or "plan"
    agent_id = _clean_str(agent_id, 64)
    truncated = False
    cap_flags: list[bool] = []

    def cap_str(value, limit: int) -> str:
        """Clean under a char cap and record when the cap actually bit."""
        if value is not None and len(str(value)) > limit:
            cap_flags.append(True)
        return _clean_str(value, limit)

    def handoff(obj) -> str:
        try:
            full = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            full = str(obj)
        if len(full) > max_chars * 12:
            cap_flags.append(True)
            full, _, _ = truncate_text(full, max_chars=max_chars * 12, marker="...")
        return full

    def done(ok, err="", *, step_count=0, waves=None, serialized=None, unresolved=None,
             cycles=None, ready=False, workflow_params="", digest_params=""):
        waves = waves or []
        serialized = serialized or []
        unresolved = unresolved or []
        cycles = cycles or []
        wave_steps = sum(len(w.get("labels", [])) for w in waves)
        return {
            "success": ok,
            "op": op,
            "step_count": step_count,
            "wave_count": len(waves),
            "sequential_steps": step_count,
            "wave_steps": wave_steps,
            "saved_slots": step_count - len(waves),
            "ready": ready,
            "waves": waves,
            "serialized": serialized,
            "unresolved": unresolved,
            "cycles": cycles,
            "workflow_params": workflow_params,
            "digest_params": digest_params,
            "truncated": truncated or bool(cap_flags),
            "error": err,
            "agent_id": agent_id,
            "past_action_summary": (
                f"parallel_planner: ready={ready} waves={len(waves)} "
                f"saved={step_count - len(waves)} steps={step_count}"
            ) if ok else f"parallel_planner failed: {err}",
        }

    if op not in _VALID_OPS:
        return done(False, f"Invalid op: {op!r}. Use plan|clear.")
    if op == "clear":
        return done(True)

    raw_steps = _parse_list(steps)
    if not raw_steps:
        return done(False, "steps must be a non-empty list (or JSON string) of step descriptors.")
    if len(raw_steps) > max_steps:
        raw_steps = raw_steps[:max_steps]
        truncated = True

    produces_map = _parse_obj(produces) or {}
    deadline = time.monotonic() + timeout_seconds

    labels: list[str] = []
    info: dict[str, dict] = {}
    declared: dict[str, list[str]] = {}
    consumes: dict[str, list[str]] = {}
    for index, step in enumerate(raw_steps):
        if time.monotonic() > deadline:
            truncated = True
            break
        if not isinstance(step, dict):
            continue
        label = cap_str(step.get("label"), 80) or f"s{index + 1}"
        if label in info:
            return done(False, f"Duplicate step label: {label!r}.")
        labels.append(label)
        info[label] = {
            "app_id": cap_str(step.get("app_id"), 80),
            "tab_label": cap_str(step.get("tab_label") or label, 80),
            "params": step.get("params") if isinstance(step.get("params"), dict) else {},
        }
        # Producer fields: per-step produces wins, else the top-level map.
        raw_prod = step.get("produces")
        if raw_prod is None:
            raw_prod = produces_map.get(label)
        prod_list = _parse_list(raw_prod) or []
        prod_fields = []
        for field in prod_list:
            field = cap_str(field, 80)
            if field and field not in prod_fields:
                prod_fields.append(field)
            if len(prod_fields) >= max_rows:
                truncated = True
                break
        declared[label] = prod_fields

        raw_cons = step.get("consumes")
        cons_list = _parse_list(raw_cons) or []
        cons_strings = []
        for item in cons_list:
            item = cap_str(item, max_chars)
            if item:
                cons_strings.append(item)
            if len(cons_strings) >= max_rows:
                truncated = True
                break
        consumes[label] = cons_strings

    if not labels:
        return done(False, "No usable step descriptors found.")

    # Token extraction: params JSON dump + consumes strings.
    deps: dict[str, set] = {label: set() for label in labels}
    unresolved: list[str] = []
    producers = {label: set(fields) for label, fields in declared.items() if fields}
    for label in labels:
        if time.monotonic() > deadline:
            truncated = True
            break
        params_json = _json_line(info[label]["params"], max_chars * 4)
        tokens = _extract_tokens(params_json, max_rows)
        for item in consumes[label]:
            for pair in _extract_tokens(item, max_rows):
                if pair not in tokens:
                    tokens.append(pair)
                if len(tokens) >= max_rows:
                    truncated = True
                    break
        for prod_label, field in tokens:
            token = "{{" + prod_label + "." + field + "}}"
            if prod_label not in producers or field not in producers[prod_label]:
                if token not in unresolved:
                    unresolved.append(token)
                    if len(unresolved) >= max_rows:
                        truncated = True
                        break
                continue
            if prod_label != label:
                deps[label].add(prod_label)
        if len(unresolved) >= max_rows:
            break

    # Cycle detection (bounded DFS); the acyclic part is still planned.
    cycles = _find_cycles(deps, labels, max_rows)
    if cycles:
        # Break one edge per cycle so level assignment terminates cleanly.
        for cycle in cycles:
            for i in range(len(cycle) - 1):
                deps[cycle[i + 1]].discard(cycle[i])

    levels = _levels(deps, labels)

    # Write-write conflicts: same produced (label, field) within a wave forces
    # the later step to serialize (one recompute of levels, per the spec).
    serialized: list[str] = []
    groups: dict[int, list[str]] = defaultdict(list)
    for label in labels:
        groups[levels[label]].append(label)
    conflict = False
    for lvl in sorted(groups):
        claimed: dict[str, str] = {}
        for label in groups[lvl]:
            for field in declared[label]:
                if field in claimed and claimed[field] != label:
                    if label not in serialized:
                        serialized.append(label)
                        deps[label].add(claimed[field])
                        conflict = True
                else:
                    claimed[field] = label
    if conflict:
        levels = _levels(deps, labels)
    if len(serialized) >= max_rows:
        serialized = serialized[:max_rows]
        truncated = True

    groups = defaultdict(list)
    for label in labels:
        groups[levels[label]].append(label)

    waves = []
    for lvl in sorted(groups):
        if len(waves) >= max_waves:
            truncated = True
            break
        wave_labels = groups[lvl][:max_rows]
        if len(groups[lvl]) > max_rows:
            truncated = True
        waves.append({
            "wave": len(waves) + 1,
            "labels": wave_labels,
            "reason": f"dependency level {lvl}",
        })

    ready = not cycles and not unresolved and not serialized
    wave1_labels = waves[0]["labels"] if waves else []
    if ready:
        wave1_steps = [
            {"app_id": info[l]["app_id"], "tab_label": info[l]["tab_label"],
             "params": info[l]["params"]}
            for l in wave1_labels
        ]
        workflow_params = handoff({
            "recipe": "custom", "stepsJson": json.dumps(wave1_steps, ensure_ascii=False,
                                                        separators=(",", ":")),
        })
    else:
        workflow_params = handoff({
            "hint": "resolve cycles/unresolved/conflicts first, then replan",
            "unresolved": unresolved[:max_rows],
            "cycles": cycles[:max_rows],
            "serialized": serialized[:max_rows],
        })
    digest_params = handoff({
        "tabs": [
            {"app_id": info[l]["app_id"], "tab_label": info[l]["tab_label"]}
            for l in labels if l in set(wave1_labels)
        ]
    })

    return done(
        True,
        step_count=len(labels),
        waves=waves,
        serialized=serialized,
        unresolved=unresolved,
        cycles=cycles,
        ready=ready,
        workflow_params=workflow_params,
        digest_params=digest_params,
    )


def generate_parallel_planner_interface(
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
        request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op'), 32)}")

    def success_lines(r: dict):
        lines = [
            f"  Steps: {r.get('step_count', 0)}  Waves: {r.get('wave_count', 0)}  "
            f"Saved: {r.get('saved_slots', 0)}  Ready: {'yes' if r.get('ready') else 'no'}",
        ]
        for wave in r.get("waves", [])[:16]:
            if not isinstance(wave, dict):
                continue
            lines.append(f"  wave {wave.get('wave', '?')}: {', '.join(wave.get('labels', []))}  "
                         f"({wave.get('reason', '')})")
        for cycle in r.get("cycles", [])[:6]:
            lines.append(f"  Cycle: {' -> '.join(cycle)}")
        for token in r.get("unresolved", [])[:8]:
            lines.append(f"  Unresolved: {token}")
        for label in r.get("serialized", [])[:8]:
            lines.append(f"  Serialized: {label}")
        if r.get("workflow_params"):
            lines.append(f"  Next (workflow): {r['workflow_params']}")
        if r.get("digest_params"):
            lines.append(f"  Next (stage_digest): {r['digest_params']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "parallel_planner",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"steps":[{"label":"s1","app_id":"fetch_url"},'
        '{"label":"s2","app_id":"html_to_text","params":{"text":"{{s1.text}}"}}]}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class ParallelPlannerHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_parallel_planner_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "parallel_planner") or {}
            except Exception:
                config = {}

        result = execute_parallel_planner(
            steps=params.get("steps"),
            produces=params.get("produces"),
            op=params.get("op", "plan") or "plan",
            max_steps=params.get("max_steps", _DEFAULT_MAX_STEPS),
            max_waves=params.get("max_waves", config.get("max_waves", _DEFAULT_MAX_WAVES)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "parallel_planner",
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "parallel_planner ran"
        return f"parallel_planner failed: {result.get('error', 'unknown error')}"
