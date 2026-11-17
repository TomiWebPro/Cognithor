from __future__ import annotations

from typing import Optional

from apps._lib.interface import build_interface, join_lines
from apps._lib.output import truncate_lines
from core.app.app_manager import AppHandler

_APP_ID = "query_planner"
_OPS = {"set_goal", "add_query", "mark", "dedupe", "next", "coverage", "clear"}
_STATUSES = {"pending", "answered", "deadend"}
_DEFAULT_MAX_QUERIES = 12
_MAX_MAX_QUERIES = 30
_DEFAULT_MAX_TEXT = 200
_MAX_MAX_TEXT = 500
_INTERFACE_LINES = 50

_STATUS_MARK = {"pending": "·", "answered": "✓", "deadend": "✗"}

# Per-agent canonical search plan. The harness rebuilds the action dict on
# every execute (both simulator and AgentRunner), so stored tab params are NOT
# fed back into execute() — they are only rendered by generate_interface().
# Keep the canonical plan here, keyed by agent_id, and echo it to _update_tabs
# so the human/agent can observe it in the tab. An explicit `queries`/`goal`
# param always wins (lets a human seed or transplant state via the simulator).
_PLANS: dict[str, dict] = {}


def _plan_key(agent_id) -> str:
    return str(agent_id or "")


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap(value, limit: int) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:limit]


def _norm(text: str) -> str:
    """Dedupe key: stripped, casefolded, whitespace-collapsed text."""
    return " ".join(str(text).casefold().split())


def _merge_hints(a, b) -> str:
    """Merge two comma-separated hint strings, dropping duplicate tokens."""
    tokens: list[str] = []
    for part in (a, b):
        for token in str(part or "").split(","):
            token = token.strip()
            if token and token not in tokens:
                tokens.append(token)
    return ", ".join(tokens)


def _normalize_queries(raw, max_text: int) -> list[dict]:
    if not isinstance(raw, list):
        return []
    rows: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = _cap(item.get("text"), max_text)
        if not text:
            continue
        status = str(item.get("status") or "pending").strip().lower()
        if status not in _STATUSES:
            status = "pending"
        rows.append({
            "text": text,
            "hints": _cap(item.get("hints"), max_text),
            "status": status,
        })
    return rows


def _dedupe(rows: list[dict], max_text: int) -> list[dict]:
    """Merge duplicate query rows into the first occurrence, drop the rest."""
    out: list[dict] = []
    positions: dict[str, int] = {}
    for row in rows:
        key = _norm(row["text"])
        if key in positions:
            first = out[positions[key]]
            first["hints"] = _cap(_merge_hints(first["hints"], row["hints"]), max_text)
            continue
        positions[key] = len(out)
        out.append(dict(row))
    return out


def _coverage(rows: list[dict]) -> str:
    counts = {status: 0 for status in _STATUSES}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return (
        f"answered={counts['answered']} pending={counts['pending']} "
        f"deadend={counts['deadend']} total={len(rows)}"
    )


def _next_query_text(row: dict) -> str:
    """Fold any site:/term: hints into the query string for a ready-to-run sketch."""
    tokens = [t.strip() for t in str(row.get("hints") or "").split(",") if t.strip()]
    return " ".join([row["text"]] + tokens).strip()


def _first_pending(rows: list[dict]) -> Optional[dict]:
    return next((row for row in rows if row["status"] == "pending"), None)


def execute_query_planner(
    params: dict, config: Optional[dict] = None, state: Optional[dict] = None
) -> dict:
    config = config if isinstance(config, dict) else {}
    state = state if isinstance(state, dict) else {}
    op = str(params.get("op") or "coverage").strip().lower()
    max_queries = _coerce_int(
        params.get("max_queries", config.get("max_queries", _DEFAULT_MAX_QUERIES)),
        _DEFAULT_MAX_QUERIES, 1, _MAX_MAX_QUERIES,
    )
    max_text = _coerce_int(
        config.get("max_text_chars", _DEFAULT_MAX_TEXT),
        _DEFAULT_MAX_TEXT, 1, _MAX_MAX_TEXT,
    )

    incoming = params.get("queries")
    rows = _normalize_queries(
        incoming if isinstance(incoming, list) else state.get("queries"),
        max_text,
    )
    goal = _cap(params.get("goal") if "goal" in params else state.get("goal"), max_text)
    original_rows = [dict(row) for row in rows]
    original_goal = goal
    error = ""

    if op not in _OPS:
        error = f"Unknown op: {op}"
    elif op == "set_goal":
        new_goal = _cap(params.get("goal"), max_text)
        if not new_goal:
            error = "goal text is required for op=set_goal"
        else:
            goal = new_goal
    elif op == "add_query":
        text = _cap(params.get("query"), max_text)
        if not text:
            error = "query text is required for op=add_query"
        elif any(_norm(row["text"]) == _norm(text) for row in rows):
            error = f"duplicate query: {text}"
        else:
            rows.append({
                "text": text,
                "hints": _cap(params.get("hints"), max_text),
                "status": "pending",
            })
            if len(rows) > max_queries:
                rows = rows[-max_queries:]
    elif op == "mark":
        index = _coerce_int(params.get("index"), 0, 0, 10 ** 9)
        status = str(params.get("status") or "answered").strip().lower()
        if not (1 <= index <= len(rows)):
            error = f"index {index} out of range (1..{len(rows)})"
        elif status not in _STATUSES:
            error = f"invalid status {status!r} (want pending|answered|deadend)"
        else:
            rows[index - 1]["status"] = status
    elif op == "dedupe":
        rows = _dedupe(rows, max_text)
    elif op == "clear":
        rows = []
        goal = ""
    # op == "next" / "coverage": no mutation

    if error:
        rows = original_rows
        goal = original_goal

    pending = _first_pending(rows)
    next_query = _next_query_text(pending) if pending else ""
    next_params = {"query": next_query} if op == "next" and next_query else {}
    coverage = _coverage(rows)
    summary = f"query_planner: {op} -> coverage={coverage}, next={next_query or '(none)'}"
    result = {
        "success": not error,
        "op": op,
        "goal": goal,
        "queries": rows,
        "query_count": len(rows),
        "coverage": coverage,
        "past_action_summary": summary,
    }
    if op == "next":
        result["next_query"] = next_query
        result["next_params"] = next_params
    if error:
        result["error"] = error
    return result


def _render_rows(rows: list[dict]) -> list[str]:
    lines: list[str] = []
    for idx, row in enumerate(rows, 1):
        mark = _STATUS_MARK.get(row["status"], "·")
        hints = f" ({row['hints']})" if row.get("hints") else ""
        lines.append(f"  {idx}. {mark} {row['status']} {row['text']}{hints}")
    return lines


def generate_query_planner_interface(
    params: dict, tab_label: Optional[str] = None
) -> str:
    max_text = _coerce_int(params.get("max_text_chars"), _DEFAULT_MAX_TEXT, 1, _MAX_MAX_TEXT)
    rows = _normalize_queries(params.get("queries"), max_text)
    goal = str(params.get("goal") or "")
    last_op = str(params.get("last_op") or "")
    last_error = params.get("last_error") or ""
    coverage = _coverage(rows)
    pending = _first_pending(rows)
    next_query = _next_query_text(pending) if pending else ""

    result = None
    if rows or last_op or goal:
        result = {
            "success": True,
            "goal": goal,
            "queries": rows,
            "coverage": coverage,
            "next_query": next_query,
            "last_op": last_op,
            "error": last_error,
        }

    def success_lines(res: dict):
        lines: list[str] = []
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        lines.extend(_render_rows(res["queries"]))
        return lines

    request_lines = [
        f"  Goal: {goal or '(not set)'}",
        f"  Coverage: {coverage}",
        f"  Next: {next_query or '(none)'}",
        "",
    ]
    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "add_query", "query": "..."}.',
    )
    out, _truncated, _lines, _chars = truncate_lines(rendered, max_lines=_INTERFACE_LINES)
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


class QueryPlannerHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_query_planner_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        config = _app_config_from(params, self)
        key = _plan_key(agent_id)
        state = _PLANS.get(key, {})
        result = execute_query_planner(params, config=config, state=state)

        last_op = result.get("op") or "coverage"
        last_error = result.get("error", "")
        _PLANS[key] = {
            "goal": result["goal"],
            "queries": result["queries"],
            "last_op": last_op,
            "last_error": last_error,
        }

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "goal": result["goal"],
                    "queries": result["queries"],
                    "last_op": last_op,
                    "last_error": last_error,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"query_planner: {result.get('op', 'coverage')}"
        )
