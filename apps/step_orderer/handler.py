"""Deterministic, read-only dependency-ordering gate for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
From a step list ({app_id, tab_label?, params?, _produces?}) and a declared
produces map, extract {{label.field}} consumption tokens, build producer->
consumer edges, topologically sort with a stable tie-break and emit ordered_steps
ready for plan_validate/workflow plus moves, unresolved tokens, cycles and a
ready flag. Stdlib only; the last result is echoed into this app's own tab via
`_update_tabs` (tab-authoritative - no new #115 module global). No I/O, no
step execution, no mutation of other tabs.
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
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("order", "clear")
_TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}")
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


def _token_split(token: str):
    """Split {{a.b}} into (label, field); a bare token maps to (label, '*')."""
    token = token.strip()
    if not token:
        return None
    if "." in token:
        label, field = token.rsplit(".", 1)
        if not label or not field:
            return None
        return label, field
    return token, "*"


def _find_cycles(deps: dict, labels: list[str], max_rows: int) -> list[list[str]]:
    """Bounded DFS over prerequisite edges; returns capped label cycles."""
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
        for dep in deps.get(node, ()):
            if dep not in color:
                continue
            if color[dep] == 1:
                idx = stack.index(dep)
                cycle = stack[idx:]
                if cycle and cycle not in cycles:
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


def execute_step_orderer(
    *,
    steps=None,
    produces=None,
    seed_fields=None,
    op="order",
    stable=True,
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
    op = op or "order"
    agent_id = _clean_str(agent_id, 64)
    truncated = False
    cap_flags: list[bool] = []

    def cap_str(value, limit: int) -> str:
        if value is not None and len(str(value)) > limit:
            cap_flags.append(True)
        return _clean_str(value, limit)

    def done(ok, err="", *, ordered_steps="", moves=None, unresolved=None,
             cycles=None, rows=None, next_hint="", step_count=0, moved_count=0,
             ready=False, ordered=False):
        moves = moves or []
        unresolved = unresolved or []
        cycles = cycles or []
        rows = rows or []
        return {
            "success": ok,
            "op": op,
            "ready": ready,
            "ordered": ordered,
            "step_count": step_count,
            "moved_count": moved_count,
            "ordered_steps": ordered_steps,
            "moves": moves,
            "unresolved": unresolved,
            "cycles": cycles,
            "rows": rows,
            "next_hint": next_hint,
            "truncated": truncated or bool(cap_flags),
            "error": err,
            "agent_id": agent_id,
            "past_action_summary": (
                f"step_orderer: ready={ready} moved={moved_count} steps={step_count} "
                f"unresolved={len(unresolved)} cycles={len(cycles)}"
            ) if ok else f"step_orderer failed: {err}",
        }

    if op not in _VALID_OPS:
        return done(False, f"Invalid op: {op!r}. Use order|clear.")
    if op == "clear":
        return done(True)

    raw_steps = _parse_list(steps)
    if not raw_steps:
        return done(False, "steps must be a non-empty list (or JSON string) of step descriptors.")
    if len(raw_steps) > max_steps:
        raw_steps = raw_steps[:max_steps]
        truncated = True

    produces_map = _parse_obj(produces) or {}
    seed = set()
    for item in (_parse_list(seed_fields) or []):
        seed_val = cap_str(item, max_chars)
        if seed_val:
            seed.add(seed_val)
    if len(seed) > max_rows:
        truncated = True

    deadline = time.monotonic() + timeout_seconds
    parsed: list[dict] = []
    labels: list[str] = []
    for index, step in enumerate(raw_steps):
        if time.monotonic() > deadline:
            truncated = True
            break
        if not isinstance(step, dict):
            return done(False, f"Step {index + 1} is not an object.")
        app_id = cap_str(step.get("app_id"), 80)
        if not app_id:
            return done(False, f"Step {index + 1} is missing a non-empty 'app_id'.")
        label = cap_str(step.get("tab_label"), 80) or f"s{index + 1}"
        # Producer fields: per-step _produces wins, else the top-level map.
        raw_prod = step.get("_produces")
        if raw_prod is None:
            raw_prod = produces_map.get(label)
        prod_fields = []
        for field in (_parse_list(raw_prod) or []):
            field = cap_str(field, 80)
            if field and field not in prod_fields:
                prod_fields.append(field)
            if len(prod_fields) >= max_rows:
                truncated = True
                break
        # Consumption tokens from the JSON-serialized params of this step.
        params = step.get("params") if isinstance(step.get("params"), dict) else {}
        params_json = _json_line(params, max_chars * 4)
        tokens: list[str] = []
        for match in _TOKEN_RE.finditer(params_json):
            text = cap_str(match.group(1), max_chars)
            if text and text not in tokens:
                tokens.append(text)
            if len(tokens) >= max_rows:
                truncated = True
                break
        step_out = {k: v for k, v in step.items() if k != "_produces"}
        parsed.append({
            "index": index,
            "app_id": app_id,
            "label": label,
            "produces": set(prod_fields),
            "tokens": tokens,
            "step_out": step_out,
        })
        labels.append(label)

    if not parsed:
        return done(False, "No usable step descriptors found.")

    index_of = {item["label"]: item["index"] for item in parsed}
    prereqs: dict[str, set[str]] = {item["label"]: set() for item in parsed}
    reason_for: dict[tuple[str, str], str] = {}
    unresolved: list[dict] = []

    for item in parsed:
        if time.monotonic() > deadline:
            truncated = True
            break
        for text in item["tokens"]:
            pair = _token_split(text)
            if pair is None:
                continue
            prod_label, field = pair
            token_str = "{{" + prod_label + ("." + field if field != "*" else "") + "}}"
            candidates = [
                other for other in parsed
                if other["label"] == prod_label
                and (field in other["produces"] or "*" in other["produces"])
            ]
            if not candidates:
                if (token_str not in seed and prod_label not in seed
                        and f"{prod_label}.{field}" not in seed):
                    entry = {
                        "token": token_str,
                        "step": item["app_id"],
                        "reason": "no producer and not in seed_fields",
                    }
                    if entry not in unresolved:
                        unresolved.append(entry)
                        if len(unresolved) >= max_rows:
                            truncated = True
                            break
                continue
            if prod_label == item["label"] and item in candidates:
                entry = {
                    "token": token_str,
                    "step": item["app_id"],
                    "reason": "self-reference",
                }
                if entry not in unresolved:
                    unresolved.append(entry)
                    if len(unresolved) >= max_rows:
                        truncated = True
                        break
                continue
            # The dependency edge exists regardless of current position (that is
            # what makes a true cycle detectable); prefer the closest producer
            # that currently appears AFTER the consumer to minimize movement.
            forward = [other for other in candidates if other["index"] > item["index"]]
            if forward:
                producer = min(forward, key=lambda o: o["index"])
            else:
                producer = min(candidates, key=lambda o: abs(o["index"] - item["index"]))
            prereqs[item["label"]].add(producer["label"])
            reason_for[(producer["label"], item["label"])] = (
                f"produces {field} for {item['app_id']}"
            )
        if len(unresolved) >= max_rows:
            break

    # Kahn's algorithm, min-heap keyed by original index for a stable order.
    indeg = {label: len(prereqs[label]) for label in labels}
    dependents: dict[str, list[str]] = {label: [] for label in labels}
    for label, pres in prereqs.items():
        for producer in pres:
            if producer in dependents:
                dependents[producer].append(label)
    heap: list[tuple[int, int, str]] = []
    for item in parsed:
        if indeg[item["label"]] == 0:
            heapq.heappush(heap, (item["index"], item["index"], item["label"]))
    order: list[str] = []
    while heap:
        _, _, label = heapq.heappop(heap)
        order.append(label)
        for child in dependents.get(label, []):
            indeg[child] -= 1
            if indeg[child] == 0:
                heapq.heappush(heap, (index_of[child], index_of[child], child))

    cycles: list[list[str]] = []
    if len(order) < len(labels):
        cycles = _find_cycles(prereqs, labels, max_rows)
        ordered_steps = ""
        ordered = False
        order_for_rows = order
        next_hint = "break cycle(s) before handing this plan to plan_validate: " + (
            " -> ".join(cycles[0]) if cycles else "remove the dependency loop"
        )
    else:
        ordered = order != labels
        order_for_rows = order
        ordered_list = [next(it["step_out"] for it in parsed if it["label"] == label)
                        for label in order]
        full = json.dumps(ordered_list, ensure_ascii=False, separators=(",", ":"))
        if len(full) > max_chars * 12:
            truncated = True
        ordered_steps = _json_line(ordered_list, max_chars * 12)
        if unresolved:
            next_hint = f"resolve {unresolved[0]['token']} before plan_validate"
        else:
            next_hint = _json_line({"steps": ordered_list}, max_chars * 12)

    ready = not cycles and not unresolved
    moves = []
    for new_pos, label in enumerate(order_for_rows):
        old_pos = index_of[label]
        # A promotion (step pulled earlier) is the reordering operation; steps
        # displaced later by that promotion are implied, not separate moves.
        if new_pos >= old_pos:
            continue
        reason = next((r for (p, c), r in reason_for.items() if p == label), "")
        if not reason:
            reason = next((f"depends on {p}" for (p, c), r in reason_for.items()
                           if c == label), "dependency order")
        moves.append({
            "app_id": next(it["app_id"] for it in parsed if it["label"] == label),
            "from": old_pos,
            "to": new_pos,
            "reason": cap_str(reason, max_chars),
        })
        if len(moves) >= max_rows:
            truncated = True
            break

    rows = []
    for item in parsed:
        new_pos = order_for_rows.index(item["label"]) if item["label"] in order_for_rows else None
        rows.append({
            "from": item["index"],
            "to": new_pos,
            "app_id": item["app_id"],
            "tab_label": item["label"],
            "consumes": [cap_str(t, max_chars) for t in item["tokens"][:max_rows]],
            "produces": [cap_str(f, max_chars) for f in sorted(item["produces"])[:max_rows]],
        })
        if len(rows) >= max_rows:
            truncated = True
            break

    return done(
        True,
        ordered_steps=ordered_steps,
        moves=moves,
        unresolved=unresolved[:max_rows],
        cycles=cycles[:max_rows],
        rows=rows,
        next_hint=cap_str(next_hint, max_chars * 12),
        step_count=len(parsed),
        moved_count=len(moves),
        ready=ready,
        ordered=ordered,
    )


def generate_step_orderer_interface(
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
            f"  Steps: {r.get('step_count', 0)}  Moved: {r.get('moved_count', 0)}  "
            f"Ready: {'yes' if r.get('ready') else 'no'}  "
            f"Ordered: {'yes' if r.get('ordered') else 'no'}  "
            f"Unresolved: {len(r.get('unresolved', []))}  Cycles: {len(r.get('cycles', []))}",
        ]
        for move in r.get("moves", [])[:12]:
            if not isinstance(move, dict):
                continue
            lines.append(
                f"  {move.get('from', '?')}->{move.get('to', '?')} "
                f"{move.get('app_id', '?')} - {move.get('reason', '')}"
            )
        for entry in r.get("unresolved", [])[:8]:
            lines.append(f"  Unresolved: {entry.get('token', '?')} ({entry.get('step', '?')})")
        for cycle in r.get("cycles", [])[:6]:
            lines.append(f"  Cycle: {' -> '.join(cycle)}")
        if r.get("next_hint"):
            lines.append(f"  Next: {r['next_hint']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "step_orderer",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"steps":[{"app_id":"csv_table","tab_label":"s1"},'
        '{"app_id":"data_join","tab_label":"s2","params":{"on":"{{s1.rows}}"}}],'
        '"produces":{"s1":["rows"]}}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class StepOrdererHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_step_orderer_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "step_orderer") or {}
            except Exception:
                config = {}

        result = execute_step_orderer(
            steps=params.get("steps"),
            produces=params.get("produces"),
            seed_fields=params.get("seed_fields"),
            op=params.get("op", "order") or "order",
            stable=params.get("stable", config.get("stable", True)) is not False,
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "step_orderer",
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "step_orderer ran"
        return f"step_orderer failed: {result.get('error', 'unknown error')}"
