"""Unified step-list front end for composed runs (preflight cluster, SPLIT A).

One ``mode`` param selects three structural lenses over a SINGLE
producer->consumer graph: shape (well-formedness), order (dependency order) and
waves (parallel Kahn fan-out levels). One shared step parser + one shared
token-extract / graph-build core; no per-mode re-implemented walkers.

Extension-only: AppHandler + apps._lib.* + stdlib only. Read-only, offline, no
step execution, no writes, no process-global state; the last result is echoed
into this app's own tab via ``_update_tabs`` (tab-authoritative).
"""
from __future__ import annotations

import heapq
import json
import re
import time
from collections import defaultdict
from typing import Optional

from apps._lib.interface import build_interface, tab_result
from apps._lib.output import truncate_text, truncate_lines, finalize_interface
from core.app.app_manager import AppHandler

_VALID_MODES = ("shape", "order", "waves")
_DEFAULT_MAX_STEPS = 12
_HARD_MAX_STEPS = 50
_DEFAULT_MAX_ROWS = 12
_HARD_MAX_ROWS = 50
_DEFAULT_MAX_CHARS = 4000
_HARD_MAX_CHARS = 20000
_DEFAULT_MAX_WAVES = 30
_HARD_MAX_WAVES = 60
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_VALUE_CHARS = 300
_INTERFACE_LINES = 50
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_REF_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_TYPE_MAP = {
    "string": str, "integer": int, "boolean": bool,
    "list": list, "object": dict,
}


# --------------------------------------------------------------------------- #
# shared small helpers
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
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _capped_value(value, max_chars: int):
    if value is None or isinstance(value, bool) or isinstance(value, (int, float)):
        return value, False
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text).strip()
    out, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return out, was or out.strip() != text


def _parse_obj(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return {}


from apps._lib.params import as_list_result as _as_list_result
def _as_list(raw):
    if isinstance(raw, tuple):
        return list(raw)
    data, _err = _as_list_result(raw)
    return data
def _json_line(obj, max_chars: int) -> str:
    """Canonical compact-JSON-then-cap body (issue #158 stand-in).

    Byte-identical to data_profile and context_audit until gate lands
    apps._lib.output.json_line. Keep this body unchanged.
    """
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _type_ok(value, want) -> bool:
    name = str(want).strip().lower()
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "boolean":
        return isinstance(value, bool)
    cls = _TYPE_MAP.get(name)
    return isinstance(value, cls) if cls else True


def _ref_name(token: str) -> str:
    text = token.strip()
    if ":" in text:  # e.g. "card:hits" -> "hits"
        text = text.split(":", 1)[1]
    return text.strip()


def _token_split(token: str):
    """Split ``{{label.field}}`` into (label, field); bare tokens map to '*'."""
    text = _ref_name(token)
    if not text:
        return None
    if "." in text:
        label, field = text.rsplit(".", 1)
        return (label, field) if label and field else None
    return text, "*"


def _walk_refs(value):
    """Yield every string nested in a params object."""
    if isinstance(value, dict):
        for sub in value.values():
            yield from _walk_refs(sub)
    elif isinstance(value, list):
        for sub in value:
            yield from _walk_refs(sub)
    elif isinstance(value, str):
        yield value


# --------------------------------------------------------------------------- #
# ONE shared step parser — every lens consumes its output
# --------------------------------------------------------------------------- #
def _parse_steps(raw, *, produces_map, max_steps, max_chars, deadline, flag):
    """Return (parsed, error). parsed rows share one shape across all lenses."""
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None, "'steps' is empty."
        if len(text) > max_chars:
            flag.append(True)
            text = text[:max_chars]
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError) as exc:
            return None, f"malformed steps JSON: {exc}"
    elif isinstance(raw, (list, tuple)):
        parsed = list(raw)
    else:
        return None, "'steps' must be a JSON string or a list."
    if not isinstance(parsed, list):
        return None, "'steps' must decode to a list."
    if not parsed:
        return None, "'steps' list is empty."
    if len(parsed) > max_steps:
        parsed = parsed[:max_steps]
        flag.append(True)

    rows = []
    for index, step in enumerate(parsed):
        if time.monotonic() > deadline:
            flag.append(True)
            break
        if not isinstance(step, dict):
            return None, f"step {index} must be a {{app_id, tab_label?, params?}} object."
        app_id = _clean_str(step.get("app_id"), 80)
        if not app_id:
            return None, f"step {index} requires a non-empty string 'app_id'."
        label = _clean_str(step.get("tab_label") or step.get("label"), 80) or f"s{index + 1}"
        params = step.get("params") if isinstance(step.get("params"), dict) else {}

        # Producer fields: per-step wins, else the top-level map.
        raw_prod = step.get("produces")
        if raw_prod is None:
            raw_prod = step.get("_produces")
        if raw_prod is None:
            raw_prod = produces_map.get(label)
        produced = []
        for field in (_as_list(raw_prod) or []):
            field = _clean_str(field, 80)
            if field and field not in produced:
                produced.append(field)
            if len(produced) >= max_chars:
                flag.append(True)
                break

        # Consumption tokens: nested params refs + explicit consumes strings.
        tokens = []
        for text_value in _walk_refs(params):
            for token in _REF_RE.findall(text_value):
                token = _clean_str(token, max_chars)
                if token and token not in tokens:
                    tokens.append(token)
                if len(tokens) >= max_chars:
                    flag.append(True)
                    break
        for item in (_as_list(step.get("consumes")) or []):
            token = _clean_str(item, max_chars)
            if token and token not in tokens:
                tokens.append(token)

        step_out = {k: v for k, v in step.items() if k not in ("_produces",)}
        rows.append({
            "index": index, "app_id": app_id, "label": label,
            "params": params, "produces": set(produced),
            "tokens": tokens, "step_out": step_out,
        })
    if not rows:
        return None, "No usable step descriptors found."
    return rows, None


# --------------------------------------------------------------------------- #
# ONE shared token/graph build — order and waves both use it
# --------------------------------------------------------------------------- #
def _find_cycles(deps: dict, labels: list, max_rows: int) -> list:
    """Bounded DFS over prerequisite edges; returns capped label cycles."""
    color = {label: 0 for label in labels}
    cycles = []
    budget = max(1, len(labels) * max(1, len(labels))) * 4

    def visit(node, stack):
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


def _build_graph(parsed, *, seed, max_rows, deadline, flag):
    """Return (prereqs, reason_for, unresolved) over the shared step rows."""
    index_of = {row["label"]: row["index"] for row in parsed}
    prereqs = {row["label"]: set() for row in parsed}
    reason_for = {}
    unresolved = []

    def add_unresolved(token, app_id, reason):
        entry = {"token": token, "step": app_id, "reason": reason}
        if entry not in unresolved:
            unresolved.append(entry)
            if len(unresolved) >= max_rows:
                flag.append(True)
            return True
        return False

    for row in parsed:
        if time.monotonic() > deadline:
            flag.append(True)
            break
        for raw in row["tokens"]:
            pair = _token_split(raw)
            if pair is None:
                continue
            prod_label, field = pair
            token_str = "{{" + prod_label + ("." + field if field != "*" else "") + "}}"
            seeded = (raw in seed or prod_label in seed or f"{prod_label}.{field}" in seed)
            candidates = [
                other for other in parsed
                if other["label"] == prod_label
                and (field in other["produces"] or "*" in other["produces"])
            ]
            if not candidates:
                if not seeded:
                    add_unresolved(token_str, row["app_id"], "no producer and not in seed_fields")
                continue
            if prod_label == row["label"] and row in candidates:
                add_unresolved(token_str, row["app_id"], "self-reference")
                continue
            # Edge exists regardless of current position (so real cycles are
            # detectable); prefer the closest producer after the consumer.
            forward = [other for other in candidates if other["index"] > row["index"]]
            producer = (min(forward, key=lambda o: o["index"]) if forward
                        else min(candidates, key=lambda o: abs(o["index"] - row["index"])))
            prereqs[row["label"]].add(producer["label"])
            reason_for[(producer["label"], row["label"])] = (
                f"produces {field} for {row['app_id']}"
            )
        if len(unresolved) >= max_rows:
            break
    return prereqs, reason_for, unresolved[:max_rows]


def _kahn_order(prereqs, parsed, labels, stable=True):
    """Topological order (min-heap; stable=input-index, else label key)."""
    index_of = {row["label"]: row["index"] for row in parsed}
    key_of = (lambda label: (index_of[label], label)) if stable else (lambda label: (label,))
    indeg = {label: len(prereqs[label]) for label in labels}
    dependents = {label: [] for label in labels}
    for label, pres in prereqs.items():
        for producer in pres:
            if producer in dependents:
                dependents[producer].append(label)
    heap = []
    for row in parsed:
        if indeg[row["label"]] == 0:
            heapq.heappush(heap, (key_of(row["label"]), row["label"]))
    order = []
    while heap:
        _, label = heapq.heappop(heap)
        order.append(label)
        for child in dependents.get(label, []):
            indeg[child] -= 1
            if indeg[child] == 0:
                heapq.heappush(heap, (key_of(child), child))
    return order


def _levels(deps, labels):
    """Kahn-style level relaxation; cyclic leftovers get a fallback level."""
    levels = {}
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


# --------------------------------------------------------------------------- #
# Per-lens runners (thin views over the shared core)
# --------------------------------------------------------------------------- #
def _run_shape(parsed, *, allowed, schema, strict, max_rows, max_chars,
               deadline, flag):
    """Well-formedness lens: unknown_app / bad_param / unbound / duplicate."""
    issues = []
    normalized = []
    produced_labels = set()
    prev_key = None

    def issue(index, app_id, reason, severity):
        issues.append({
            "step": index, "severity": severity,
            "app_id": app_id, "reason": reason,
        })

    for row in parsed:
        if time.monotonic() > deadline:
            flag.append(True)
            break
        app_id = row["app_id"]
        sev = "error" if strict else "warning"
        if allowed is not None and app_id not in allowed:
            issue(row["index"], app_id, f"unknown_app: {app_id!r} is not in known_apps", sev)
        for pname, want in (_parse_obj(schema.get(app_id)) or {}).items():
            if pname in row["params"] and not _type_ok(row["params"][pname], want):
                issue(row["index"], app_id, f"bad_param: {pname!r} should be {want}", sev)
        for token in row["tokens"]:
            pair = _token_split(token)
            name = pair[0] if pair else _ref_name(token)
            if name and name not in produced_labels:
                issue(row["index"], app_id,
                      f"unbound_ref: {{{{{token}}}}} has no earlier tab_label {name!r}",
                      "warning")
        key = (app_id, row["label"])
        if prev_key is not None and key == prev_key:
            issue(row["index"], app_id,
                  "redundant_step: identical to the immediately previous step", "warning")
        prev_key = key
        produced_labels.add(row["label"])

        clean = {}
        for pname, value in row["params"].items():
            capped, was = _capped_value(value, _VALUE_CHARS)
            clean[_clean_str(pname, 64)] = capped
            if was:
                flag.append(True)
        norm = {"app_id": app_id}
        if row["label"]:
            norm["tab_label"] = row["label"]
        if clean:
            norm["params"] = clean
        normalized.append(norm)

    if len(issues) > max_rows:
        issues = issues[:max_rows]
        flag.append(True)
    valid = not any(i["severity"] == "error" for i in issues)
    workflow_params = ""
    if valid:
        workflow_params, was, _ = truncate_text(
            _json_line({"steps": normalized}, max_chars), max_chars=max_chars, marker="...")
        if was:
            flag.append(True)
    return {
        "valid": valid, "issues": issues, "issue_count": len(issues),
        "step_count": len(normalized), "normalized_steps": normalized,
        "workflow_params": workflow_params, "ready": valid,
        "report": f"shape: valid={valid} steps={len(normalized)} issues={len(issues)}",
    }


def _run_order(parsed, prereqs, reason_for, unresolved, *, max_rows, max_chars,
               deadline, flag, stable=True):
    """Dependency-order lens: stable topo sort + moves + next-step hint."""
    labels = [row["label"] for row in parsed]
    index_of = {row["label"]: row["index"] for row in parsed}
    order = _kahn_order(prereqs, parsed, labels, stable=stable)
    cycles = _find_cycles(prereqs, labels, max_rows) if len(order) < len(labels) else []
    by_label = {row["label"]: row for row in parsed}

    if cycles:
        ordered_steps = ""
        ordered = False
        next_hint = ("break cycle(s) before handing this plan to plan_validate: "
                     + (" -> ".join(cycles[0]) if cycles else "remove the dependency loop"))
        order_for_rows = order
    else:
        ordered = order != labels
        order_for_rows = order
        ordered_list = [by_label[label]["step_out"] for label in order]
        # Issue #451: fixed ~3 KB bound, not 12x the display cap.
        full = _json_line(ordered_list, 3000)
        if len(full) > 3000:
            flag.append(True)
        ordered_steps = full
        next_hint = (f"resolve {unresolved[0]['token']} before plan_validate"
                     if unresolved else _json_line({"steps": ordered_list}, 3000))

    ready = not cycles and not unresolved
    moves = []
    for new_pos, label in enumerate(order_for_rows):
        old_pos = index_of[label]
        if new_pos >= old_pos:
            continue
        reason = next((r for (p, _c), r in reason_for.items() if p == label), "")
        if not reason:
            reason = next((f"depends on {p}" for (p, c), r in reason_for.items()
                           if c == label), "dependency order")
        moves.append({
            "app_id": by_label[label]["app_id"], "from": old_pos, "to": new_pos,
            "reason": _clean_str(reason, max_chars),
        })
        if len(moves) >= max_rows:
            flag.append(True)
            break

    rows = []
    for row in parsed:
        new_pos = order_for_rows.index(row["label"]) if row["label"] in order_for_rows else None
        rows.append({
            "from": row["index"], "to": new_pos, "app_id": row["app_id"],
            "tab_label": row["label"],
            "consumes": [_clean_str(t, max_chars) for t in row["tokens"][:max_rows]],
            "produces": [_clean_str(f, max_chars) for f in sorted(row["produces"])[:max_rows]],
        })
        if len(rows) >= max_rows:
            flag.append(True)
            break
    return {
        "ready": ready, "ordered": ordered, "step_count": len(parsed),
        "ordered_steps": ordered_steps, "moves": moves, "moved_count": len(moves),
        "unresolved": unresolved, "cycles": cycles, "rows": rows,
        "next_hint": next_hint,
        "workflow_params": next_hint if ready and not cycles else "",
        "report": (f"order: ready={ready} moved={len(moves)} steps={len(parsed)} "
                   f"unresolved={len(unresolved)} cycles={len(cycles)}"),
    }


def _run_waves(parsed, prereqs, unresolved, *, max_waves, max_rows, max_chars,
               deadline, flag):
    """Parallel-fan-out lens: Kahn levels + write-write conflict serialization."""
    labels = [row["label"] for row in parsed]
    by_label = {row["label"]: row for row in parsed}
    cycles = _find_cycles(prereqs, labels, max_rows)
    deps = {label: set(pres) for label, pres in prereqs.items()}
    for cycle in cycles:
        for i in range(len(cycle) - 1):
            deps[cycle[i + 1]].discard(cycle[i])

    levels = _levels(deps, labels)
    serialized = []
    groups = defaultdict(list)
    for label in labels:
        groups[levels[label]].append(label)
    conflict = False
    for lvl in sorted(groups):
        claimed = {}
        for label in groups[lvl]:
            for field in by_label[label]["produces"]:
                if field in claimed and claimed[field] != label:
                    if label not in serialized:
                        serialized.append(label)
                        deps[label].add(claimed[field])
                        conflict = True
                else:
                    claimed[field] = label
    if conflict:
        levels = _levels(deps, labels)
    if len(serialized) > max_rows:
        serialized = serialized[:max_rows]
        flag.append(True)

    groups = defaultdict(list)
    for label in labels:
        groups[levels[label]].append(label)
    waves = []
    for lvl in sorted(groups):
        if len(waves) >= max_waves:
            flag.append(True)
            break
        wave_labels = groups[lvl][:max_rows]
        if len(groups[lvl]) > max_rows:
            flag.append(True)
        waves.append({
            "wave": len(waves) + 1, "labels": wave_labels,
            "reason": f"dependency level {lvl}",
        })

    ready = not cycles and not unresolved and not serialized
    wave1 = waves[0]["labels"] if waves else []
    if ready:
        wave1_steps = [
            {"app_id": by_label[l]["app_id"], "tab_label": by_label[l]["label"],
             "params": by_label[l]["params"]}
            for l in wave1
        ]
        # Issue #540: fixed ~2-4 KB bound, not 8x the advertised cap.
        workflow_params = _json_line({
            "recipe": "custom",
            "stepsJson": _json_line(wave1_steps, 3000),
        }, 3000)
    else:
        workflow_params = _json_line({
            "hint": "resolve cycles/unresolved/conflicts first, then replan",
            "unresolved": unresolved[:max_rows], "cycles": cycles[:max_rows],
            "serialized": serialized[:max_rows],
        }, 3000)
    digest_params = _json_line({
        "tabs": [{"app_id": by_label[l]["app_id"], "tab_label": by_label[l]["label"]}
                 for l in wave1]
    }, 3000)
    return {
        "ready": ready, "step_count": len(labels), "waves": waves,
        "wave_count": len(waves), "saved_slots": len(labels) - len(waves),
        "serialized": serialized, "unresolved": unresolved, "cycles": cycles,
        "workflow_params": workflow_params, "digest_params": digest_params,
        "report": (f"waves: ready={ready} waves={len(waves)} saved={len(labels) - len(waves)} "
                   f"serialized={len(serialized)} steps={len(labels)}"),
    }


# --------------------------------------------------------------------------- #
# Unified entry point
# --------------------------------------------------------------------------- #
def execute_plan_validate(
    *,
    mode="shape",
    steps=None,
    known_apps=None,
    param_schema=None,
    strict=True,
    produces=None,
    seed_fields=None,
    stable=True,
    max_steps=_DEFAULT_MAX_STEPS,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    max_waves=_DEFAULT_MAX_WAVES,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
    op="",
) -> dict:
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_rows = _clamp_int(max_rows, _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    max_waves = _clamp_int(max_waves, _DEFAULT_MAX_WAVES, 1, _HARD_MAX_WAVES)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    mode = _clean_str(mode or "shape", 16) or "shape"
    agent_id = _clean_str(agent_id, 64)
    deadline = time.monotonic() + timeout_seconds
    flag = []  # append True whenever a cap actually bit

    result = {
        "success": True, "mode": mode, "agent_id": agent_id,
        "valid": False, "ready": False, "issue_count": 0, "issues": [],
        "step_count": 0, "normalized_steps": [], "ordered_steps": "",
        "moves": [], "moved_count": 0, "ordered": False, "waves": [],
        "wave_count": 0, "saved_slots": 0, "serialized": [], "rows": [],
        "unresolved": [], "cycles": [], "next_hint": "", "report": "",
        "workflow_params": "", "digest_params": "",
        "truncated": False, "error": "",
    }

    def finish(err=""):
        result["error"] = err
        result["truncated"] = bool(flag)
        result["success"] = not err
        summary = result["report"] or f"{mode}: steps={result['step_count']}"
        result["past_action_summary"] = (
            summary + (" (capped)" if result["truncated"] else "")
        ) if not err else f"plan_validate ({mode}) failed: {err}"
        return result

    if mode not in _VALID_MODES:
        return finish(f"unknown mode {mode!r}; use shape|order|waves")
    if _clean_str(op, 16) == "clear":  # legacy step_orderer/parallel_planner clear
        result["report"] = f"{mode}: cleared"
        return finish()

    parsed, err = _parse_steps(
        steps, produces_map=_parse_obj(produces) or {},
        max_steps=max_steps, max_chars=max_chars, deadline=deadline, flag=flag)
    if err:
        return finish(err)
    result["step_count"] = len(parsed)

    seed = set()
    for item in (_as_list(seed_fields) or []):
        seed_val = _clean_str(item, max_chars)
        if seed_val:
            seed.add(seed_val)
    if len(seed) > max_rows:
        flag.append(True)

    labels = [row["label"] for row in parsed]
    prereqs, reason_for, unresolved = _build_graph(
        parsed, seed=seed, max_rows=max_rows, deadline=deadline, flag=flag)
    result["unresolved"] = unresolved

    if mode == "shape":
        allowed = set(str(a) for a in (_as_list(known_apps) or [])) or None
        view = _run_shape(
            parsed, allowed=allowed, schema=_parse_obj(param_schema) or {},
            strict=bool(strict), max_rows=max_rows, max_chars=max_chars,
            deadline=deadline, flag=flag)
    elif mode == "order":
        view = _run_order(
            parsed, prereqs, reason_for, unresolved,
            max_rows=max_rows, max_chars=max_chars, deadline=deadline, flag=flag,
            stable=stable)
        result["cycles"] = view.get("cycles", [])
    else:  # waves
        view = _run_waves(
            parsed, prereqs, unresolved, max_waves=max_waves,
            max_rows=max_rows, max_chars=max_chars, deadline=deadline, flag=flag)
        result["cycles"] = view.get("cycles", [])
    result.update(view)
    return finish()


# --------------------------------------------------------------------------- #
# Interface + handler (<= 50 lines per mode via apps/_lib/interface)
# --------------------------------------------------------------------------- #
def generate_plan_validate_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)
    res = result if isinstance(result, dict) else {}
    agent = _clean_str(params.get("agent_id") or res.get("agent_id"), 64)
    mode = _clean_str(params.get("mode") or res.get("mode") or "shape", 16)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    request_lines.append(f"  Mode: {mode}")

    def success_lines(r: dict):
        m = r.get("mode") or "shape"
        lines = [
            f"  Mode: {m}  Steps: {r.get('step_count', 0)}  "
            f"Ready: {'yes' if r.get('ready') else 'no'}"
        ]
        if m == "shape":
            lines.append(f"  Valid: {r.get('valid')}  Issues: {r.get('issue_count', 0)}")
            for issue in r.get("issues", [])[:8]:
                lines.append(
                    f"  step[{issue.get('step')}] {issue.get('severity')} "
                    f"{issue.get('app_id')}: {issue.get('reason')}"
                )
        elif m == "order":
            lines.append(
                f"  Moved: {r.get('moved_count', 0)}  "
                f"Ordered: {'yes' if r.get('ordered') else 'no'}"
            )
            for move in r.get("moves", [])[:8]:
                lines.append(
                    f"  {move.get('from', '?')}->{move.get('to', '?')} "
                    f"{move.get('app_id', '?')} - {move.get('reason', '')}"
                )
        else:  # waves
            lines.append(
                f"  Waves: {r.get('wave_count', 0)}  Saved: {r.get('saved_slots', 0)}  "
                f"Serialized: {len(r.get('serialized', []))}"
            )
            for wave in r.get("waves", [])[:8]:
                lines.append(f"  wave {wave.get('wave', '?')}: {', '.join(wave.get('labels', []))}")
        for entry in r.get("unresolved", [])[:4]:
            lines.append(f"  Unresolved: {entry.get('token', entry) if isinstance(entry, dict) else entry}")
        for cycle in r.get("cycles", [])[:3]:
            lines.append(f"  Cycle: {' -> '.join(cycle)}")
        # Issue #540: bound the display; full blobs stay in the result.
        if r.get("workflow_params"):
            lines.append(f"  Next (workflow): {_clean_str(r['workflow_params'], 300)}")
        if r.get("digest_params"):
            lines.append(f"  Next (digest): {_clean_str(r['digest_params'], 300)}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "plan_validate", tab_label, request_lines, res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"mode":"shape","steps":'
        '[{"app_id":"file_search","tab_label":"s1","params":{}}],'
        '"known_apps":["file_search"]} .',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=12000)
    out = finalize_interface(out, was_truncated)
    return out


class PlanValidateHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_plan_validate_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "plan_validate") or {}
            except Exception:
                config = {}

        # max_rows honors the old plan_validate `max_issues` param as an alias.
        max_rows = params.get("max_rows", params.get("max_issues",
                              config.get("max_rows", _DEFAULT_MAX_ROWS)))
        result = execute_plan_validate(
            mode=params.get("mode", "shape") or "shape",
            steps=params.get("steps"),
            known_apps=params.get("known_apps"),
            param_schema=params.get("param_schema"),
            strict=params.get("strict", config.get("strict", True)),
            produces=params.get("produces"),
            seed_fields=params.get("seed_fields"),
            stable=params.get("stable", config.get("stable", True)) is not False,
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_rows=max_rows,
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            max_waves=params.get("max_waves", config.get("max_waves", _DEFAULT_MAX_WAVES)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            op=params.get("op", ""),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "plan_validate",
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "plan_validate ran"
        return f"plan_validate failed: {result.get('error', 'unknown error')}"
