"""Per-agent tab-state research-loop front gate held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. A raw user
question is scoped against fixed cue tables (no I/O, no network) into capped
ambiguity rows, clarifying questions, an assumed-scope refined goal, a part list
and ready-to-paste query_planner / answer_outline hand-offs. The last result is
echoed to this app's own tab via _update_tabs under the same _tab_label so it
survives the per-turn context rebuild (the query_planner/answer_outline
tab-authoritative pattern — issue #115; the module-local _STATE map is a
fallback only). No filesystem, network or shell I/O, no code execution and no
writes to any other tab. Stdlib json/re only; no new helper.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "question_intake"
_OPS = {"scope", "clear"}

_DEFAULT_MAX_CHARS = 500
_HARD_MAX_CHARS = 1000
_DEFAULT_MAX_ROWS = 12
_HARD_MAX_ROWS = 30

_HANDOFF_CHARS = 900
_INTERFACE_LINES = 50
_TITLE_CHARS = 60

# Fixed cue tables (word-boundary, case-insensitive). field drives resolution.
_VAGUE_METRIC = (
    "best", "good", "great", "fast", "faster", "cheap", "cheaper", "strong",
    "secure", "reliable", "modern", "major", "significant", "leading", "top",
    "popular", "easy",
)
_RELATIVE_TIME = (
    "recent", "recently", "latest", "currently", "now", "today", "this year",
    "still", "nowadays",
)
_PLACE = ("here", "locally", "nearby", "in the area")
_BREADTH = ("all", "every", "any", "everyone", "always", "never")
_DEIXIS = ("it", "they", "this", "that", "these", "those", "the new one", "above", "mentioned")

# field -> kind it resolves (deixis resolves only via explicit `basis`).
_FIELD_KIND = {
    "metric": "vague_metric",
    "time": "missing_scope",
    "place": "missing_scope",
    "population": "overbreadth",
    "basis": "ambiguous_reference",
}
_SCOPE_FIELDS = ("metric", "time", "place", "population", "basis")

_EXPLICIT_TIME = re.compile(
    r"\b(?:19|20)\d{2}\b|\b\d{4}-\d{2}-\d{2}\b|"
    r"\b(?:last|next|past|previous)\s+\d{1,3}\s*"
    r"(?:days?|weeks?|months?|years?)\b",
    re.I,
)
_MULTI_AND = re.compile(r"\band also\b|\bas well as\b|^and\b", re.I)
_AND_TOKEN = re.compile(r"\band\b", re.I)
_PART_SPLIT = re.compile(r"\?|;|\s+and also\s+|\s+as well as\s+", re.I)

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"op": "scope", '
    '"question": "What is the best framework and why?"}.'
)

# Fallback only; tab state (intake_state param / own tab) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _cap_ex(value, max_chars: int):
    """Return (capped single-line text, was_truncated)."""
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, bool(tr)


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_cap(value, default: int, lo: int, hi: int):
    """Return (value, ok). None/'' = default; bad/out-of-range = (default, False)."""
    if value is None or value == "":
        return default, True
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default, False
    if n < lo or n > hi:
        return default, False
    return n, True


def _as_bool(value, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "y"):
        return True
    if text in ("false", "0", "no", "n"):
        return False
    return default


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "question": "", "context": "", "ambiguities": [], "parts": [],
        "clarifying_questions": [], "refined_goal": "", "assumptions": [],
        "uncovered": [], "ready": False, "query_params": "",
        "outline_params": "", "truncated": False,
    }


def _cue_rows(question: str, context: str, max_chars: int):
    """Detect fixed-cue ambiguities. Returns a list of {cue,kind,field,severity,reason}."""
    rows: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    suffix = f" (context: {context})" if context else ""

    def add(cue: str, kind: str, field: str, severity: str, reason: str):
        key = (kind, field, cue.casefold())
        if key in seen:
            return
        seen.add(key)
        rows.append({
            "cue": _cap(cue, max_chars), "kind": kind, "field": field,
            "severity": severity, "reason": _cap(reason + suffix, max_chars),
        })

    for cue in _VAGUE_METRIC:
        m = re.search(r"\b" + re.escape(cue) + r"\b", question, re.I)
        if m:
            add(m.group(0), "vague_metric", "metric", "high",
                "no comparison dimension defined")

    if not _EXPLICIT_TIME.search(question):
        for cue in _RELATIVE_TIME:
            m = re.search(r"\b" + re.escape(cue) + r"\b", question, re.I)
            if m:
                add(m.group(0), "missing_scope", "time", "high",
                    "relative time cue with no explicit window")
                break

    for cue in _PLACE:
        m = re.search(r"\b" + re.escape(cue) + r"\b", question, re.I)
        if m:
            add(m.group(0), "missing_scope", "place", "high",
                "place cue with no named location or region")
            break

    for cue in _BREADTH:
        m = re.search(r"\b" + re.escape(cue) + r"\b", question, re.I)
        if m:
            add(m.group(0), "overbreadth", "population", "high",
                "universal breadth with no population bound")
            break

    for cue in _DEIXIS:
        m = re.search(r"\b" + re.escape(cue) + r"\b", question, re.I)
        if m:
            add(m.group(0), "ambiguous_reference", "basis", "medium",
                "reference has no antecedent in the question")
            break

    triggers: list[str] = []
    if question.count("?") > 1:
        triggers.append("multiple '?'")
    if ";" in question:
        triggers.append("';'")
    m = _MULTI_AND.search(question)
    if m:
        triggers.append(m.group(0).strip())
    if len(_AND_TOKEN.findall(question)) >= 2 and not triggers:
        triggers.append("multiple 'and'")
    if triggers:
        add(triggers[0], "multi_part", "", "low",
            "multiple intents in one question")

    return rows


def _build_parts(question: str, max_rows: int, max_chars: int):
    """Split a question into capped [{id,text}] parts."""
    segments = [seg.strip(" \t\n\r?;") for seg in _PART_SPLIT.split(question)]
    parts: list[dict] = []
    for seg in segments:
        text, _tr = _cap_ex(seg, max_chars)
        if text:
            parts.append({"id": f"p{len(parts) + 1}", "text": text})
        if len(parts) >= max_rows:
            break
    if not parts:
        parts = [{"id": "p1", "text": _cap(question, max_chars)}]
    return parts


def _clarifying(rows: list[dict], max_rows: int, max_chars: int) -> list[str]:
    out: list[str] = []
    for row in rows:
        cue = row.get("cue", "")
        kind = row.get("kind", "")
        field = row.get("field", "")
        if kind == "vague_metric":
            q = f"By '{cue}', which metric should be used (e.g. speed, cost, accuracy)?"
        elif kind == "missing_scope" and field == "time":
            q = f"What time window should '{cue}' cover?"
        elif kind == "missing_scope" and field == "place":
            q = "Which location/region?"
        elif kind == "overbreadth":
            q = f"Should '{cue}' mean literally all, or a named subset?"
        elif kind == "ambiguous_reference":
            q = f"What does '{cue}' refer to?"
        elif kind == "multi_part":
            q = "Answer the parts independently or prioritise one?"
        else:
            q = f"How should '{cue}' be interpreted?"
        text, _tr = _cap_ex(q, max_chars)
        if text:
            out.append(text)
        if len(out) >= max_rows:
            break
    return out


def _scope(params: dict, config: dict, state: dict) -> dict:
    """Compute a scoped result from params; never mutates state. Returns result+_state."""
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    max_chars, ok1 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    max_rows, ok2 = _parse_cap(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    clarify = _as_bool(
        params.get("clarify", config.get("clarify", True)), True,
    )

    question, qtr = _cap_ex(params.get("question"), max_chars)
    context, ctr = _cap_ex(params.get("context", ""), max_chars)
    truncated = bool(qtr or ctr)

    def failed(err: str, op: str = "scope") -> dict:
        work = dict(state)
        work.update({"has_executed": True, "last_op": op, "last_error": err,
                     "question": question, "truncated": truncated})
        return {
            "success": False, "op": op, "error": err, "question": question,
            "ambiguities": [], "parts": [], "clarifying_questions": [],
            "refined_goal": "", "assumptions": [], "uncovered": [],
            "ready": False, "query_params": "", "outline_params": "",
            "truncated": truncated,
            "past_action_summary": f"question_intake failed: {err}",
            "_state": work,
        }

    if not (ok1 and ok2):
        return failed("max_chars/max_rows must be integers in range")
    if not question:
        return failed("question is required for op=scope")

    raw_scope = params.get("assumed_scope")
    scope: dict = {}
    if raw_scope is None or raw_scope == "":
        scope = {}
    elif isinstance(raw_scope, dict):
        scope = raw_scope
    elif isinstance(raw_scope, str):
        try:
            loaded = json.loads(raw_scope)
        except (ValueError, TypeError):
            return failed("assumed_scope must be a valid JSON object")
        if not isinstance(loaded, dict):
            return failed("assumed_scope must be a JSON object")
        scope = loaded
    else:
        return failed("assumed_scope must be an object or JSON string")

    assumed_fields: set[str] = set()
    assumptions: list[str] = []
    for field in _SCOPE_FIELDS:
        if field not in scope:
            continue
        value, tr = _cap_ex(scope.get(field), max_chars)
        truncated = truncated or tr
        if value:
            assumed_fields.add(field)
            assumptions.append(f"Assumed {field}: {value}")
            if len(assumptions) >= max_rows:
                truncated = True
                break

    all_rows = _cue_rows(question, context, max_chars)
    open_rows = [
        r for r in all_rows
        if not (r.get("field") and r["field"] in assumed_fields)
    ]
    if len(open_rows) > max_rows:
        truncated = True
        open_rows = open_rows[:max_rows]

    uncovered = sorted({r["field"] for r in open_rows if r.get("field")})
    blocking = [r for r in open_rows if r.get("kind") != "multi_part"]
    ready = not blocking

    goal_chunks = [question]
    if assumptions:
        goal_chunks.append("Assumptions: " + "; ".join(assumptions))
    for dim in uncovered:
        goal_chunks.append(f"[scope TBD: {dim}]")
    refined_goal, rtr = _cap_ex(" ".join(goal_chunks), max_chars)
    truncated = truncated or rtr

    parts = _build_parts(question, max_rows, max_chars)
    clarifying = _clarifying(open_rows, max_rows, max_chars) if clarify else []

    first_text = parts[0]["text"] if parts else question
    query_obj = [
        {"op": "set_goal", "goal": refined_goal},
        {"op": "add_query", "query": first_text},
    ]
    query_params, qp_tr, _qtotal = truncate_text(
        json.dumps(query_obj, ensure_ascii=False), max_chars=_HANDOFF_CHARS, marker="",
    )
    outline_obj = {
        "op": "init",
        "title": question[:_TITLE_CHARS],
        "question": refined_goal,
        "sections": [
            {"id": p["id"], "title": p["text"], "question": p["text"]}
            for p in parts
        ],
    }
    outline_params, op_tr, _ototal = truncate_text(
        json.dumps(outline_obj, ensure_ascii=False), max_chars=_HANDOFF_CHARS, marker="",
    )
    truncated = truncated or bool(qp_tr or op_tr)

    summary = (
        f"question_intake: scope -> ready={'yes' if ready else 'no'} "
        f"ambiguities={len(open_rows)} parts={len(parts)}"
    )
    next_work = {
        "has_executed": True, "last_op": "scope", "last_error": "",
        "question": question, "context": context, "ambiguities": open_rows,
        "parts": parts, "clarifying_questions": clarifying,
        "refined_goal": refined_goal, "assumptions": assumptions,
        "uncovered": uncovered, "ready": ready, "query_params": query_params,
        "outline_params": outline_params, "truncated": truncated,
    }
    result = {
        "success": True, "op": "scope", "question": question,
        "ambiguities": open_rows, "parts": parts,
        "clarifying_questions": clarifying, "refined_goal": refined_goal,
        "assumptions": assumptions, "uncovered": uncovered, "ready": ready,
        "query_params": query_params, "outline_params": outline_params,
        "truncated": truncated, "past_action_summary": summary,
        "_state": next_work,
    }
    return result


def execute_question_intake(params: dict, config: dict, state: dict) -> dict:
    """Dispatch op=scope/clear. Tab state is read-only; result carries the new state."""
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "scope").strip().lower()

    if op not in _OPS:
        work = dict(state)
        work.update({"has_executed": True, "last_op": op,
                     "last_error": f"Unknown op: {op}"})
        return {
            "success": False, "op": op, "error": f"Unknown op: {op}",
            "question": "", "ambiguities": [], "parts": [],
            "clarifying_questions": [], "refined_goal": "", "assumptions": [],
            "uncovered": [], "ready": False, "query_params": "",
            "outline_params": "", "truncated": False,
            "past_action_summary": f"question_intake failed: Unknown op: {op}",
            "_state": work,
        }
    if op == "clear":
        empty = _empty_state()
        return {
            "success": True, "op": "clear", "question": "", "ambiguities": [],
            "parts": [], "clarifying_questions": [], "refined_goal": "",
            "assumptions": [], "uncovered": [], "ready": False,
            "query_params": "", "outline_params": "", "truncated": False,
            "past_action_summary": "question_intake: cleared",
            "_state": empty,
        }
    return _scope(params, config, state)


def _load_state(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                return loaded
        except (ValueError, TypeError):
            pass
    return {}


def generate_intake_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = _load_state(params.get("intake_state"))
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error,
            "question": state.get("question", ""),
            "refined_goal": state.get("refined_goal", ""),
            "ambiguities": state.get("ambiguities", []),
            "parts": state.get("parts", []),
            "assumptions": state.get("assumptions", []),
            "uncovered": state.get("uncovered", []),
            "clarifying_questions": state.get("clarifying_questions", []),
            "ready": bool(state.get("ready")),
            "query_params": state.get("query_params", ""),
            "outline_params": state.get("outline_params", ""),
        }

    ambiguities = state.get("ambiguities") if isinstance(state.get("ambiguities"), list) else []
    parts = state.get("parts") if isinstance(state.get("parts"), list) else []
    request_lines = [
        f"  Ready: {'yes' if state.get('ready') else 'no'}  "
        f"Ambiguities: {len(ambiguities)}  Parts: {len(parts)}",
    ]
    if state.get("question"):
        request_lines.append(f"  Q: {_cap(state.get('question', ''), 200)}")
    if state.get("uncovered"):
        request_lines.append(f"  Uncovered: {', '.join(state['uncovered'])}")
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines: list[str] = []
        for row in ambiguities[:12]:
            if not isinstance(row, dict):
                continue
            field = row.get("field") or "-"
            lines.append(
                f"  ! {row.get('kind', '')}/{field} '{row.get('cue', '')}' "
                f"— {row.get('reason', '')}"
            )
        for assumption in (state.get("assumptions") or [])[:8]:
            lines.append(f"  + {assumption}")
        for question in (state.get("clarifying_questions") or [])[:12]:
            lines.append(f"  ? {question}")
        if res.get("refined_goal"):
            lines.append(f"  Goal: {_cap(res['refined_goal'], 300)}")
        for i, part in enumerate(parts[:8], 1):
            if isinstance(part, dict):
                lines.append(f"  {i}. ({part.get('id', '')}) {part.get('text', '')}")
        handoff = state.get("query_params") or state.get("outline_params") or ""
        if handoff:
            lines.append("  Next: " + _cap(handoff, 360))
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )
    out, _tr, _l, _c = truncate_lines(rendered, max_lines=_INTERFACE_LINES)
    return out


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    config = params.get("_app_config")
    if isinstance(config, dict):
        return config
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _row_get(row, key: str, default=None):
    """Read a field from a dict or a sqlite3.Row."""
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default


def _tab_state(ctx, agent_id, tab_label) -> dict:
    """Read this app's own tab state back through the injected context (read-only)."""
    if not agent_id:
        return {}
    mgr = getattr(ctx, "_agent_app_mgr", None)
    rows = None
    finder = getattr(mgr, "list_open_apps", None)
    if callable(finder):
        try:
            rows = finder(agent_id)
        except Exception:
            rows = None
    if rows is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                rows = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, 40),
                )
            except Exception:
                rows = None
    for row in (rows or []):
        try:
            app_id = str(_row_get(row, "app_id", "") or "")
            label = str(_row_get(row, "tab_label", "") or "")
            raw = _row_get(row, "params", None)
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(params, dict) and isinstance(params.get("intake_state"), dict):
            return params["intake_state"]
    return {}


class QuestionIntakeHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_intake_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = _load_state(params.get("intake_state"))
        if not state:
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_question_intake(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "intake_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"question_intake: {result.get('op', 'scope')}"
        )
