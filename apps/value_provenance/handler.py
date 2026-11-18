"""Deterministic offline value-lineage and taint tracker for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
A named lineage graph records where each handed-off field came from; ``trace``
follows source_step/source_field links and flags unbound / stale / untrusted /
unverified values and cycles. State lives in this app's own tab and is echoed
via _update_tabs (issue #115: no module global). Nothing is executed, no other
tab is mutated, and no filesystem/network/shell I/O occurs.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_EDGES = 80
_HARD_MAX_EDGES = 200
_DEFAULT_MAX_DEPTH = 6
_HARD_MAX_DEPTH = 12
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 500
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_MAX_HOPS = 64
_MAX_TARGETS = 40
_MAX_ROWS = 40
_HARD_GRAPHS = 40
_INTERFACE_LINES = 50
_FLAG_ORDER = ("unbound", "stale", "untrusted", "unverified", "cycle")
_VALID_OPS = ("record", "trace", "list", "clear")
_DEFAULT_UNTRUSTED = "refuted,uncertain,failed,fallback,skipped"
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 160) -> str:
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
    if depth >= 5:
        flags["truncated"] = True
        return _clean_str(value, max_chars)
    if isinstance(value, list):
        if len(value) > 24:
            flags["truncated"] = True
        return [_cap_value(v, max_chars, deadline, flags, depth + 1) for v in value[:24]]
    if isinstance(value, dict):
        if len(value) > 24:
            flags["truncated"] = True
        out = {}
        for k in sorted(value.keys(), key=lambda x: str(x))[:24]:
            out[_clean_str(k, 80)] = _cap_value(value[k], max_chars, deadline, flags, depth + 1)
        return out
    capped, was, _ = truncate_text(str(value), max_chars=max_chars, marker="...")
    flags["truncated"] = flags["truncated"] or was
    return capped


def _disp(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return str(value)


def _parse_iso(value: str):
    """Return a timezone-aware datetime or None."""
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except (ValueError, TypeError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _normalise_edge(item, max_chars: int, deadline: float, flags: dict):
    """Return a normalised edge dict or None (no field = unresolved)."""
    if not isinstance(item, dict):
        return None
    raw_field = item.get("field", item.get("name", item.get("key")))
    field = _clean_str(raw_field, max_chars)
    if not field:
        return None
    status = _clean_str(item.get("status"), 80).lower()
    return {
        "field": field,
        "step": _clean_str(item.get("step", item.get("app_step", "")), 80),
        "app_id": _clean_str(item.get("app_id"), 80),
        "value": _cap_value(item.get("value"), max_chars, deadline, flags),
        "source_step": _clean_str(item.get("source_step"), 80),
        "source_field": _clean_str(item.get("source_field"), max_chars),
        "source_app": _clean_str(item.get("source_app"), 80),
        "status": status,
        "as_of": _clean_str(item.get("as_of"), 80),
        "checked": bool(item.get("checked", item.get("passed", False))),
    }


def _parse_edges(raw, max_edges: int, max_chars: int, deadline: float, flags: dict):
    """Return (edges, error, unresolved). Accepts JSON string / list / dict / wrapped result."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return [], "", 0
    value = raw
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return [], "edges_json must be valid JSON.", 0
    if isinstance(value, dict):
        for key in ("edges", "cards", "rows", "steps", "observations", "results", "result", "values"):
            if isinstance(value.get(key), list):
                value = value[key]
                break
        else:
            value = [value]
    if not isinstance(value, list):
        return [], "edges_json must be a JSON list of edges.", 0
    edges = []
    unresolved = 0
    seen = set()
    for item in value:
        if time.monotonic() > deadline:
            flags["truncated"] = True
            break
        edge = _normalise_edge(item, max_chars, deadline, flags)
        if edge is None:
            unresolved += 1
            continue
        key = (edge["field"], edge["source_step"], edge["source_field"])
        if key in seen:  # idempotent dedupe
            continue
        seen.add(key)
        edges.append(edge)
        if len(edges) >= max_edges:
            if len(value) > max_edges:
                flags["truncated"] = True
            break
    if len(value) > len(edges) + unresolved:
        flags["truncated"] = True
    return edges, "", unresolved


def _seed_state(value, max_edges: int, max_chars: int, deadline: float, flags: dict):
    """Parse a state_json seed into {graphs, last}; explicit seed wins."""
    state = {"graphs": {}, "last": {}}
    if value is None:
        return state
    if isinstance(value, str):
        if not value.strip():
            return state
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            flags["truncated"] = True
            return state
    if isinstance(value, list):  # legacy: bare edge list -> default graph
        edges, err, _ = _parse_edges(value, max_edges, max_chars, deadline, flags)
        state["graphs"]["default"] = edges
        return state
    if not isinstance(value, dict):
        return state
    raw_graphs = value.get("graphs", {})
    if isinstance(raw_graphs, dict):
        for name, lst in list(raw_graphs.items())[:_HARD_GRAPHS]:
            if not isinstance(lst, list):
                continue
            edges, err, _ = _parse_edges(lst, max_edges, max_chars, deadline, flags)
            state["graphs"][_clean_str(name, 80) or "default"] = edges
    elif isinstance(raw_graphs, list):
        edges, err, _ = _parse_edges(raw_graphs, max_edges, max_chars, deadline, flags)
        state["graphs"]["default"] = edges
    last = value.get("last", {})
    if isinstance(last, dict):
        state["last"] = dict(last)
    return state


def _state_str(state: dict) -> str:
    return _json_line(state, 24000)


def _edge_view(edge: dict) -> dict:
    return {
        "field": edge["field"],
        "step": edge["step"],
        "value": edge["value"],
        "source_step": edge["source_step"],
        "source_field": edge["source_field"],
        "status": edge["status"],
        "as_of": edge["as_of"],
    }


def _trace_graph(
    edges, target_fields, as_of, stale_after_seconds, untrusted_set, require_check,
    max_depth, max_chars, deadline, flags,
):
    """Return (rows, tainted_rows, cycles, origins, counts, trustworthy)."""
    by_key = {}
    by_field = {}
    for edge in edges:
        by_key[(edge["step"], edge["field"])] = edge
        by_field.setdefault(edge["field"], edge)
        if edge["step"]:
            by_field.setdefault(f"{edge['step']}.{edge['field']}", edge)

    def find_next(cur):
        ss, sf = cur["source_step"], cur["source_field"]
        if not sf:
            return None
        for key in ((ss, sf), ("", sf), ("", f"{ss}.{sf}" if ss else sf)):
            if key in by_key:
                return by_key[key]
        for key in (sf, (f"{ss}.{sf}" if ss else sf)):
            if key in by_field:
                return by_field[key]
        return None

    if target_fields and target_fields.strip():
        targets = [t.strip() for t in target_fields.split(",") if t.strip()]
    else:
        targets = list(dict.fromkeys(e["field"] for e in edges))
    if len(targets) > _MAX_TARGETS:
        flags["truncated"] = True
        targets = targets[:_MAX_TARGETS]

    reference = _parse_iso(as_of)
    rows = []
    cycles = []
    origins = set()
    counts = Counter()

    for target in targets:
        if time.monotonic() > deadline:
            flags["truncated"] = True
            break
        nodes = []
        seen = set()
        cur = by_field.get(target)
        while cur is not None and len(nodes) < max_depth:
            label = f"{cur['step']}.{cur['field']}" if cur["step"] else cur["field"]
            if label in seen:
                counts["cycle"] += 1
                cycles.append(" <- ".join(n["label"] for n in nodes) + " <- " + label + " (cycle)")
                break
            seen.add(label)
            nodes.append({"label": label, "edge": cur})
            nxt = find_next(cur)
            cur = nxt
        if cur is not None and len(nodes) >= max_depth:
            flags["truncated"] = True

        chain_labels = [n["label"] for n in nodes]
        origin_label = chain_labels[-1] if chain_labels else target
        origin_edge = nodes[-1]["edge"] if nodes else None
        origins.add(origin_label)

        node_flags = []
        reason_parts = []
        for node in nodes:
            edge = node["edge"]
            label = node["label"]
            if _disp(edge["value"]) and not edge["source_step"]:
                node_flags.append("unbound")
                reason_parts.append(f"{label} literal with no source")
            if edge["status"] and edge["status"] in untrusted_set:
                node_flags.append("untrusted")
                reason_parts.append(f"{label} status={edge['status']}")
            if reference is not None and stale_after_seconds > 0 and edge["as_of"]:
                stamp = _parse_iso(edge["as_of"])
                if stamp is not None and (reference - stamp).total_seconds() > stale_after_seconds:
                    node_flags.append("stale")
                    reason_parts.append(f"{label} as_of older than {stale_after_seconds}s")
        if require_check and (not nodes or not any(n["edge"]["checked"] for n in nodes)):
            node_flags.append("unverified")
            reason_parts.append("no step_check pass marker in chain")

        flags_set = {f for f in node_flags}
        for f in flags_set:
            counts[f] += 1
        reason, was, _ = truncate_text("; ".join(reason_parts), max_chars=max_chars, marker="...")
        flags["truncated"] = flags["truncated"] or was
        chain, was, _ = truncate_text(" <- ".join(chain_labels), max_chars=max_chars * 4, marker="...")
        flags["truncated"] = flags["truncated"] or was
        rows.append({
            "field": target,
            "chain": chain,
            "origin": origin_label,
            "flags": [f for f in _FLAG_ORDER if f in flags_set],
            "status": origin_edge["status"] if origin_edge else "",
            "as_of": origin_edge["as_of"] if origin_edge else "",
            "reason": reason,
        })

    rows.sort(key=lambda r: (not r["flags"], r["field"]))
    if len(rows) > _MAX_ROWS:
        flags["truncated"] = True
        rows = rows[:_MAX_ROWS]
    tainted = [
        {"field": r["field"], "flags": r["flags"], "reason": r["reason"]}
        for r in rows if r["flags"]
    ]
    trustworthy = all(counts[f] == 0 for f in _FLAG_ORDER)
    return rows, tainted, cycles, origins, counts, trustworthy


def _handoffs(tainted, rows, max_chars: int, deadline: float, flags: dict):
    """Build ready-to-paste repair/audit payloads for tainted fields."""
    hints = {
        "dryrun_hint": "", "check_hint": "", "remap_hint": "",
        "ground_hint": "", "report_hint": "", "assumption_hint": "",
    }
    if not tainted:
        return hints
    fields = [r["field"] for r in tainted[:8]]
    unverified = [r["field"] for r in rows if "unverified" in r.get("flags", [])][:8]
    cap = max(400, max_chars * 8)
    hints["dryrun_hint"] = _json_line(
        {"op": "dryrun", "steps": [{"label": "reverify", "app_id": "value_provenance",
                                    "params": {"op": "trace", "target_fields": ",".join(fields)}}],
         "samples_json": "{}"}, cap)
    if unverified:
        hints["check_hint"] = _json_line(
            {"op": "set", "label": "origin_check",
             "expectation": {"required": {f: "any" for f in unverified}}, "forbid": []}, cap)
    hints["remap_hint"] = _json_line(
        {"source_json": _json_line({f: "<trusted-origin>" for f in fields[:3]}, max_chars),
         "mapping_json": _json_line([{"target": f, "source_path": f} for f in fields[:3]], max_chars)},
        cap)
    hints["ground_hint"] = _json_line(
        {"op": "review", "answer_fields": fields, "note": "re-ground tainted values before delivery"}, cap)
    hints["report_hint"] = _json_line(
        {"goal": "verify tainted value lineage", "quality_signals": {"tainted_fields": fields}}, cap)
    hints["assumption_hint"] = _json_line(
        {"op": "declare", "assumptions": [f"{f}: origin unverifiable" for f in fields[:5]]}, cap)
    return hints


def _report(op, name, edge_count, rows, tainted, cycles, origins, counts, trustworthy, hints, max_chars):
    lines = []
    if op == "record":
        lines.append(f"Graph: {name}  Edges: {edge_count}")
    elif op == "list":
        lines.append(f"Graphs: {name}")
    elif op == "clear":
        lines.append(f"Cleared: {name}  Edges: {edge_count}")
    else:
        letters = "/".join(str(counts[f]) for f in _FLAG_ORDER)
        lines.append(
            f"Fields: {len(rows)}  Origins: {len(origins)}  Tainted: {len(tainted)}  "
            f"Trustworthy: {'yes' if trustworthy else 'no'}  Flags: U/S/T/V/C={letters}"
        )
    for r in (rows or [])[:_MAX_ROWS]:
        flags = ",".join(r.get("flags", [])) or "-"
        lines.append(f"  {r['field']} <- {r.get('origin', '')} [{flags}] {r.get('reason', '')}")
    for cycle in (cycles or [])[:5]:
        lines.append(f"  cycle: {cycle}")
    for key in ("dryrun_hint", "check_hint", "remap_hint", "ground_hint", "report_hint", "assumption_hint"):
        if hints.get(key):
            hint, _, _ = truncate_text(hints[key], max_chars=max_chars, marker="...")
            lines.append(f"  Next [{key}]: {hint}")
    if op == "list" and isinstance(name, list):
        for g in name[:_MAX_ROWS]:
            lines.append(f"  {g}")
    capped, _, _ = truncate_text("\n".join(lines), max_chars=max(1200, max_chars * 12), marker="...")
    return capped


def execute_value_provenance(
    *,
    state_seed=None,
    op="trace",
    name="default",
    edges_json=None,
    target_fields="",
    as_of="",
    stale_after_seconds=0,
    untrusted_statuses=_DEFAULT_UNTRUSTED,
    require_check=True,
    max_edges=_DEFAULT_MAX_EDGES,
    max_depth=_DEFAULT_MAX_DEPTH,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_edges = _clamp_int(max_edges, _DEFAULT_MAX_EDGES, 1, _HARD_MAX_EDGES)
    max_depth = _clamp_int(max_depth, _DEFAULT_MAX_DEPTH, 1, _HARD_MAX_DEPTH)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    stale_after_seconds = _clamp_int(stale_after_seconds, 0, 0, 8640000)
    invalid_op = op not in _VALID_OPS
    op = op if not invalid_op else "trace"
    name = _clean_str(name, 80) or "default"
    as_of = _clean_str(as_of, 80)
    flags = {"truncated": False}
    deadline = time.monotonic() + timeout_seconds

    untrusted_set = {
        s.strip().lower() for s in str(untrusted_statuses).split(",") if s.strip()
    }
    state = _seed_state(state_seed, max_edges, max_chars, deadline, flags)
    graphs = state["graphs"]

    def done(ok, err="", *, edge_count=0, rows=None, tainted=None, cycles=None,
             origins=None, counts=None, trustworthy=False, hints=None, graph_names=None):
        rows = rows or []
        tainted = tainted or []
        cycles = cycles or []
        origins = origins or set()
        counts = counts or Counter({f: 0 for f in _FLAG_ORDER})
        hints = hints or {}
        report_name = graph_names if graph_names is not None else name
        report = _report(op, report_name, edge_count, rows, tainted, cycles,
                         origins, counts, trustworthy, hints, max_chars)
        return {
            "success": ok,
            "op": op,
            "name": name,
            "edge_count": edge_count,
            "traced_count": len(rows),
            "origin_count": len(origins),
            "flag_counts": {f: counts.get(f, 0) for f in _FLAG_ORDER},
            "trustworthy": bool(trustworthy),
            "fields": rows,
            "tainted": tainted,
            "cycles": cycles,
            "report": report,
            "dryrun_hint": hints.get("dryrun_hint", ""),
            "check_hint": hints.get("check_hint", ""),
            "remap_hint": hints.get("remap_hint", ""),
            "ground_hint": hints.get("ground_hint", ""),
            "report_hint": hints.get("report_hint", ""),
            "assumption_hint": hints.get("assumption_hint", ""),
            "truncated": bool(flags["truncated"]),
            "error": err,
            "agent_id": _clean_str(agent_id, 64),
            "state_json": _state_str(state),
            "past_action_summary": (
                f"value_provenance: {op} -> fields={len(rows)} tainted={len(tainted)} "
                f"trustworthy={bool(trustworthy)}"
            ) if ok else f"value_provenance failed: {err}",
        }

    if invalid_op:
        return done(False, "Unknown op; use record|trace|list|clear.")
    if as_of and _parse_iso(as_of) is None:
        return done(False, "as_of must be an ISO date/time.")

    graph = graphs.get(name, [])

    if op == "record":
        new_edges, err, unresolved = _parse_edges(edges_json, max_edges, max_chars, deadline, flags)
        if err:
            return done(False, err)
        existing = {(e["field"], e["source_step"], e["source_field"]) for e in graph}
        added = 0
        for edge in new_edges:
            key = (edge["field"], edge["source_step"], edge["source_field"])
            if key in existing:
                continue
            if len(graph) >= max_edges:
                graph.pop(0)
                flags["truncated"] = True
            graph.append(edge)
            existing.add(key)
            added += 1
        graphs[name] = graph
        state["last"][name] = {"op": "record", "added": added, "unresolved": unresolved}
        return done(True, edge_count=len(graph))

    if op == "clear":
        if name in graphs:
            graphs.pop(name, None)
        state["last"].pop(name, None)
        return done(True, edge_count=0)

    if op == "list":
        names = sorted(graphs.keys())
        sizes = {g: len(graphs[g]) for g in names}
        state["last"]["list"] = sizes
        return done(True, edge_count=sum(sizes.values()), graph_names=names)

    # trace
    inline, err, unresolved = _parse_edges(edges_json, max_edges, max_chars, deadline, flags)
    if err:
        return done(False, err)
    if inline:
        # Stateless inline trace: merge (without mutating stored graph).
        working = list(graph)
        known = {(e["field"], e["source_step"], e["source_field"]) for e in working}
        for edge in inline:
            key = (edge["field"], edge["source_step"], edge["source_field"])
            if key not in known:
                working.append(edge)
                known.add(key)
    else:
        working = graph

    rows, tainted, cycles, origins, counts, trustworthy = _trace_graph(
        working, target_fields, as_of, stale_after_seconds, untrusted_set,
        bool(require_check), max_depth, max_chars, deadline, flags,
    )
    hints = _handoffs(tainted, rows, max_chars, deadline, flags)
    state["last"][name] = {
        "op": "trace", "fields": len(rows), "tainted": len(tainted),
        "trustworthy": trustworthy, "counts": {f: counts[f] for f in _FLAG_ORDER},
    }
    return done(
        True, edge_count=len(working), rows=rows, tainted=tainted, cycles=cycles,
        origins=origins, counts=counts, trustworthy=trustworthy, hints=hints,
    )


def generate_value_provenance_interface(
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
    request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op') or 'trace', 24)}")
    request_lines.append(f"  Graph: {_clean_str(params.get('name') or res.get('name') or 'default', 80)}")

    def success_lines(r: dict):
        lines = [f"  {_clean_str(r.get('report'), 2000)}"]
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "value_provenance",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run {"op":"record","edges_json":[{"field":"answer.x","step":"s3","source_step":"s2","source_field":"y"},{"field":"y","step":"s2","source_step":"s1","source_field":"raw"},{"field":"raw","step":"s1","value":42}]} then {"op":"trace","target_fields":"answer.x"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=12000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class ValueProvenanceHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_value_provenance_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        if not config and agent_id:
            try:
                loaded = self.ctx.get_app_config(agent_id, "value_provenance")
                if isinstance(loaded, dict):
                    config = loaded
            except Exception:
                config = {}
        if not isinstance(config, dict):
            config = {}

        def pick(key, default):
            if key in params:
                return params.get(key)
            return config.get(key, default)

        state = params.get("state_json")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(self.ctx, agent_id):
                if tab.get("app_id") == "value_provenance" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("state_json")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_value_provenance(
            state_seed=state,
            op=params.get("op", "trace") or "trace",
            name=params.get("name", "default") or "default",
            edges_json=params.get("edges_json"),
            target_fields=params.get("target_fields", ""),
            as_of=params.get("as_of", ""),
            stale_after_seconds=pick("stale_after_seconds", 0),
            untrusted_statuses=pick("untrusted_statuses", _DEFAULT_UNTRUSTED),
            require_check=pick("require_check", True),
            max_edges=pick("max_edges", _DEFAULT_MAX_EDGES),
            max_depth=pick("max_depth", _DEFAULT_MAX_DEPTH),
            max_chars=pick("max_chars", _DEFAULT_MAX_CHARS),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k not in ("state_json",)
            }
            result["_update_tabs"] = [{
                "app_id": "value_provenance",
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
            return result.get("past_action_summary") or "value_provenance ran"
        return f"value_provenance failed: {result.get('error', 'unknown error')}"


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
