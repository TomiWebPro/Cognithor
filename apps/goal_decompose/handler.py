"""Per-agent, tab-state goal -> acceptance-criteria compiler for the compose loop.

Extension-only: the only core import is AppHandler. It compiles text into params
(it never runs another app): ordered sub-goals from deterministic splitting,
measurable criteria in goal_gate.check vocabulary, gaps for unmeasurable
sub-goals, and ready-to-paste goal_gate.set / task_board.add payloads. State
lives in this app's own tab (re-read via the injected context), never a module
global. Clean ctx.get_app_config() / tab helpers are requested in
proposals/_lib-requests.md.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import (
    app_header,
    error_line,
    join_lines,
    not_executed,
    status_open,
)
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "goal_decompose"
_VALID_OPS = ("decompose", "list", "clear")
_VALID_STYLES = ("auto", "strict", "loose")
_DEFAULT_MAX_SUBGOALS = 6
_HARD_MAX_SUBGOALS = 12
_DEFAULT_MAX_CRITERIA = 20
_HARD_MAX_CRITERIA = 40
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 500
_MAX_GOAL_CHARS = 1200
_MAX_NAME_CHARS = 80
_MAX_INTERFACE_LINES = 50
_TODO = "<TODO>"
_CONNECTORS = ("after that", "and finally", "then", "and", ";", ",")
_VERB_INTENTS = (
    (("fetch", "get", "read", "search", "retrieve"), "fetch"),
    (("list", "enumerate"), "list"),
    (("compare", "diff"), "compare"),
    (("compute", "calculate", "count"), "compute"),
    (("verify", "check", "ensure"), "verify"),
    (("save", "store", "write"), "save"),
)


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, cap: int) -> str:
    text = "".join(c for c in str(value or "") if c >= " " or c in "\t\n")
    return text.strip()[:max(0, cap)]


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    cfg = params.get("_app_config")
    if isinstance(cfg, dict):
        return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _field(rec, name: str, default=None):
    if rec is None:
        return default
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:  # sqlite3.Row and other row-like objects
        value = rec[name]
    except (KeyError, IndexError, TypeError):
        return getattr(rec, name, default)
    return value if value is not None else default


def _parse_obj(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _read_live_result(ctx, agent_id: str, tab_label: str) -> dict:
    """Re-read this app's last stored result from its own tab (tab-authoritative)."""
    mgr = getattr(ctx, "_agent_app_mgr", None)
    svc = getattr(mgr, "_svc", None)
    query = getattr(svc, "query", None)
    records = []
    if callable(query):
        try:
            records = query(
                "SELECT app_id, tab_label, params FROM agent_open_apps "
                "WHERE agent_id = ? AND app_id = ? ORDER BY opened_at LIMIT 20",
                (agent_id, _APP_ID),
            ) or []
        except Exception:
            records = []
    if not records:
        finder = getattr(mgr, "list_open_apps", None)
        if callable(finder):
            try:
                records = finder(agent_id) or []
            except Exception:
                records = []
    for rec in records:
        if _field(rec, "app_id") != _APP_ID:
            continue
        if tab_label and _field(rec, "tab_label") != tab_label:
            continue
        stored = _parse_obj(_field(rec, "params"))
        if isinstance(stored, dict) and isinstance(stored.get("result"), dict):
            return stored["result"]
    return {}


def _split_subgoals(goal: str) -> list[str]:
    """Split on ordered/bulleted markers, newlines, semicolons and connectors.

    Connectors inside quotes are preserved; order is kept.
    """
    text = re.sub(r"(?m)^\s*(?:\d+[.)]|[-*\u2022])\s*", "", goal.strip())
    text = re.sub(r"(?<!\w)\d+[.)]\s+", "; ", text)  # inline "2) verify..." markers
    text = re.sub(r"\s*\n\s*", "; ", text)
    parts: list[str] = []
    buf: list[str] = []
    low = text.lower()
    quote = None
    i = 0
    while i < len(text):
        c = text[i]
        if c in ("'", '"', "\u201c", "\u201d"):
            if quote is None:
                quote = c
            elif quote == c:
                quote = None
            buf.append(c)
            i += 1
            continue
        matched = None
        if quote is None:
            for conn in _CONNECTORS:
                if not low.startswith(conn, i):
                    continue
                if conn in (",", ";"):  # punctuation needs no word boundaries
                    matched = conn
                    break
                before_ok = i == 0 or not text[i - 1].isalnum()
                after = i + len(conn)
                after_ok = after >= len(text) or not text[after].isalnum()
                if before_ok and after_ok:
                    matched = conn
                    break
        if matched:
            parts.append("".join(buf))
            buf = []
            i += len(matched)
            continue
        buf.append(c)
        i += 1
    parts.append("".join(buf))
    out = []
    for piece in parts:
        cleaned = piece.strip(" \t\n,;:")
        if cleaned:
            out.append(cleaned)
    return out


def _intent_for(text: str) -> str:
    low = text.lower()
    for verbs, intent in _VERB_INTENTS:
        if any(re.search(r"\b" + re.escape(v) + r"\b", low) for v in verbs):
            return intent
    return "unknown"


def _named_number(text: str) -> str:
    """First explicit integer in the text (prefer an 'at least N' phrase)."""
    m = re.search(r"(?:at\s+least|minimum\s+of|>=?)\s*(\d+)", text, re.IGNORECASE)
    if not m:
        m = re.search(r"\b(\d+)\b", text)
    return m.group(1) if m else ""


def _criteria_for(sub: dict, style: str, max_chars: int) -> tuple[list[dict], list[dict]]:
    """Return (candidate criteria, gap rows) for one sub-goal."""
    intent = sub["intent"]
    text = sub["text"]
    low = text.lower()
    base = {"source": "<goal>", "field": "items"}
    checks: list[tuple[str, str, object, str]] = []  # (op, field, value, rationale)
    gap_reason = ""

    if intent == "fetch":
        n = _named_number(text)
        checks.append(("count_at_least", "items", n or 1,
                       "goal names a count" if n else "fetch must yield at least one item"))
    elif intent == "list":
        checks.append(("non_empty", "items", None, "list must yield at least one item"))
    elif intent == "compare":
        checks.append(("exists", "verdict", None, "a comparison must produce a verdict"))
        verdict = next((w for w in ("supported", "contradicted") if w in low), "")
        if verdict:
            checks.append(("eq", "verdict", verdict, f"goal names expected verdict '{verdict}'"))
        else:
            gap_reason = "no expected verdict named \u2014 supply 'supported' or 'contradicted'"
    elif intent == "compute":
        n = _named_number(text)
        at_least = re.search(r"(?:at\s+least|minimum\s+of)\s*(\d+)", text, re.IGNORECASE)
        if at_least:
            checks.append(("count_at_least", "items", at_least.group(1),
                           f"goal names count {at_least.group(1)}"))
        else:
            checks.append(("gt", "value", n if n else _TODO,
                           f"goal names threshold {n}" if n else "no numeric threshold in goal"))
            if not n:
                gap_reason = "no numeric/expected value in goal \u2014 supply it"
    elif intent == "verify":
        n = _named_number(text)
        checks.append(("contains", "text", n if n else _TODO,
                       f"goal names expected value {n}" if n else "no expected value in goal"))
        if not n:
            gap_reason = "no numeric/expected value in goal \u2014 supply it"
    elif intent == "save":
        checks.append(("exists", "path", None, "a save must produce an artifact path"))
    else:
        gap_reason = "no intent verb recognised \u2014 supply a measurable check"

    crits: list[dict] = []
    for op, field, value, rationale in checks:
        measurable = op in ("exists", "non_empty") or (value is not None and value != _TODO)
        crit = {
            "id": f"c{len(crits) + 1}",
            "subgoal": sub["id"],
            "label": _clean_str(f"{sub['id']} {op}", 80),
            "check": {"source": base["source"], "field": field, "op": op, "value": value},
            "rationale": _clean_str(rationale, max_chars),
            "measurable": measurable,
        }
        if style == "strict" and not measurable:
            continue
        crits.append(crit)

    if gap_reason:  # a flagged sub-goal is not ready-to-verify
        for c in crits:
            c["measurable"] = False

    gaps: list[dict] = []
    if gap_reason:
        gaps.append({
            "subgoal": sub["id"],
            "reason": _clean_str(gap_reason, max_chars),
            "hint": _clean_str(f"refine {sub['id']}: {sub['text'][:80]}", max_chars),
        })
    return crits, gaps


def decompose_goal(
    *,
    goal: str,
    name: str = "default",
    context=None,
    style: str = "auto",
    max_subgoals: int = _DEFAULT_MAX_SUBGOALS,
    max_criteria: int = _DEFAULT_MAX_CRITERIA,
    max_chars: int = _DEFAULT_MAX_CHARS,
    timeout_seconds: int = 10,
    agent_id: str = "",
) -> dict:
    goal = _clean_str(goal, _MAX_GOAL_CHARS)
    name = _clean_str(name, _MAX_NAME_CHARS) or "default"
    truncated = bool(goal) and len(str(goal or "").strip()) > _MAX_GOAL_CHARS
    deadline = time.monotonic() + max(1, min(30, timeout_seconds))

    def fail(err: str) -> dict:
        return {
            "success": False, "op": "decompose", "name": name, "error": err,
            "subgoals": [], "criteria": [], "gaps": [],
            "counts": {"subgoals": 0, "criteria": 0, "measurable": 0, "unmeasurable": 0},
            "ready": False, "truncated": truncated, "agent_id": agent_id,
        }

    if not goal:
        return fail("goal is required for decompose")
    if style not in _VALID_STYLES:
        return fail(f"Unknown criteria_style: {style!r}")
    max_subgoals = _clamp_int(max_subgoals, _DEFAULT_MAX_SUBGOALS, 1, _HARD_MAX_SUBGOALS)
    max_criteria = _clamp_int(max_criteria, _DEFAULT_MAX_CRITERIA, 1, _HARD_MAX_CRITERIA)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)

    ctx_obj = _parse_obj(context)
    if context not in (None, "", {}, "{}") and ctx_obj is None:
        return fail("context_json must be a JSON object")

    pieces: list[str] = []
    if isinstance(ctx_obj, dict) and isinstance(ctx_obj.get("subgoals"), list):
        pieces = [_clean_str(x, max_chars) for x in ctx_obj["subgoals"]]
        pieces = [p for p in pieces if p]
        if len(pieces) > max_subgoals:
            truncated = True
    if not pieces:
        pieces = _split_subgoals(goal)
    if not pieces:
        return fail("goal produced no sub-goals")

    subs: list[dict] = []
    prev = None
    for piece in pieces[:max_subgoals]:
        if time.monotonic() > deadline:
            truncated = True
            break
        gid = f"g{len(subs) + 1}"
        subs.append({
            "id": gid,
            "text": _clean_str(piece, max_chars),
            "depends_on": prev,
            "intent": _intent_for(piece),
        })
        prev = gid
    if len(pieces) > len(subs):
        truncated = True

    all_crits: list[dict] = []
    gaps: list[dict] = []
    for sub in subs:
        if time.monotonic() > deadline:
            truncated = True
            break
        crits, sub_gaps = _criteria_for(sub, style, max_chars)
        all_crits.extend(crits)
        gaps.extend(sub_gaps)
    if len(all_crits) > max_criteria:
        truncated = True
    all_crits = all_crits[:max_criteria]
    for idx, c in enumerate(all_crits, 1):  # unique ids across all sub-goals
        c["id"] = f"c{idx}"

    measurable = sum(1 for c in all_crits if c["measurable"])
    covered = {c["subgoal"] for c in all_crits if c["measurable"]}
    if not covered:
        covered = {c["subgoal"] for c in all_crits}
    for sub in subs:
        if sub["id"] not in covered and not any(g["subgoal"] == sub["id"] for g in gaps):
            gaps.append({
                "subgoal": sub["id"],
                "reason": "no criterion emitted for this sub-goal \u2014 supply one",
                "hint": _clean_str(f"refine {sub['id']}", max_chars),
            })
    gaps = gaps[:max_subgoals]

    gate_criteria = [
        {"id": c["id"], "label": c["label"], "check": c["check"]}
        for c in all_crits
    ]
    goal_set_params = json.dumps(
        {"op": "set", "goal": {"id": name, "text": goal, "criteria": gate_criteria}},
        ensure_ascii=False,
    )
    task_lines = []
    for sub in subs:
        task_lines.append(json.dumps(
            {"op": "add", "task": sub["text"], "title": name}, ensure_ascii=False
        ))
    ready = bool(all_crits) and measurable == len(all_crits) and all(
        s["id"] in covered for s in subs
    )

    result = {
        "success": True,
        "op": "decompose",
        "name": name,
        "goal": goal,
        "agent_id": agent_id,
        "subgoals": subs,
        "criteria": all_crits,
        "goal_set_params": goal_set_params,
        "task_add_params": "\n".join(task_lines),
        "ready": ready,
        "gaps": gaps,
        "counts": {
            "subgoals": len(subs),
            "criteria": len(all_crits),
            "measurable": measurable,
            "unmeasurable": len(all_crits) - measurable,
        },
        "truncated": truncated,
        "error": "",
    }
    result["past_action_summary"] = (
        f"goal_decompose: decompose -> subgoals={len(subs)} criteria={len(all_crits)} "
        f"ready={ready}" + (" (truncated)" if truncated else "")
    )
    return result


def generate_goal_decompose_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header(_APP_ID, tab_label), status_open(), ""]
    if result is None:
        result = params.get("result") or params.get("last_result")

    goal = (result or {}).get("goal") or params.get("goal") or ""
    if goal:
        goal, _, _ = truncate_text(str(goal), max_chars=200, marker="\u2026")
        lines.append(f"  Goal: {goal}")

    if result and result.get("success"):
        counts = result.get("counts") or {}
        lines.append(
            f"  Sub-goals: {counts.get('subgoals', 0)}  Criteria: {counts.get('criteria', 0)}  "
            f"Measurable: {counts.get('measurable', 0)}  Ready: {result.get('ready')}"
        )
        by_sub: dict[str, list[str]] = {}
        for c in result.get("criteria", []):
            chk = c.get("check") or {}
            by_sub.setdefault(c.get("subgoal", "?"), []).append(
                f"{chk.get('op', '?')}({chk.get('field', '?')}) [{c.get('id', '?')}]"
            )
        for sub in result.get("subgoals", []):
            row = f"  {sub.get('id', '?')} {sub.get('text', '')[:60]}"
            checks = by_sub.get(sub.get("id"), [])
            if checks:
                row += " \u2192 " + ", ".join(checks[:2])
            lines.append(row)
        gaps = result.get("gaps") or []
        if gaps:
            lines.append(f"  Gaps: {len(gaps)}")
            for g in gaps[:4]:
                lines.append(f"    {g.get('subgoal', '?')}: {g.get('reason', '')[:90]}")
        if result.get("ready"):
            lines.append("  Next: paste goal_set_params into goal_gate.set; task_add_params into task_board.add")
        else:
            lines.append("  Next: fill the <TODO> gaps, then re-run with criteria_style=strict")
        if result.get("truncated"):
            lines.append("  (output truncated to caps)")
    elif result:
        lines.append(error_line(result))
    else:
        lines.append(not_executed(
            'Run decompose with {"goal":"fetch sources, compare claims, then save a report"}.'
        ))

    out, _, _, _ = truncate_lines("\n".join(lines), max_lines=_MAX_INTERFACE_LINES, max_chars=6000)
    return out


class GoalDecomposeHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_goal_decompose_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)
        op = str(params.get("op") or "decompose").lower()
        name = _clean_str(params.get("name"), _MAX_NAME_CHARS) or "default"

        if op == "clear":
            result = {
                "success": True, "op": "clear", "name": name, "agent_id": agent_id,
                "subgoals": [], "criteria": [], "gaps": [], "ready": False,
                "counts": {"subgoals": 0, "criteria": 0, "measurable": 0, "unmeasurable": 0},
                "goal_set_params": "", "task_add_params": "", "truncated": False,
                "past_action_summary": f"goal_decompose: clear {name}",
            }
        elif op == "list":
            live = _read_live_result(getattr(self, "ctx", None), agent_id,
                                     tab_label or "")
            found = live.get("result") if isinstance(live.get("result"), dict) else live
            result = dict(found) if found else {
                "success": True, "op": "list", "name": name, "agent_id": agent_id,
                "subgoals": [], "criteria": [], "gaps": [], "ready": False,
                "counts": {"subgoals": 0, "criteria": 0, "measurable": 0, "unmeasurable": 0},
                "truncated": False, "past_action_summary": "goal_decompose: list (empty)",
            }
            result["op"] = "list"
            result.setdefault("success", True)
        elif op == "decompose":
            result = decompose_goal(
                goal=params.get("goal", ""),
                name=name,
                context=params.get("context_json", "{}"),
                style=str(params.get("criteria_style", config.get("criteria_style", "auto"))).lower(),
                max_subgoals=params.get("max_subgoals", config.get("max_subgoals", _DEFAULT_MAX_SUBGOALS)),
                max_criteria=params.get("max_criteria", config.get("max_criteria", _DEFAULT_MAX_CRITERIA)),
                max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
                timeout_seconds=_clamp_int(config.get("timeout_seconds", 10), 10, 1, 30),
                agent_id=agent_id,
            )
        else:
            result = {
                "success": False, "op": op, "name": name, "agent_id": agent_id,
                "error": f"Unknown op: {op!r} (want decompose|list|clear)",
                "subgoals": [], "criteria": [], "gaps": [], "ready": False,
                "counts": {"subgoals": 0, "criteria": 0, "measurable": 0, "unmeasurable": 0},
                "truncated": False,
            }

        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {"result": stored},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or (
                f"goal_decompose: {result.get('op', 'decompose')}"
            )
        return f"goal_decompose failed: {result.get('error', 'unknown error')}"
