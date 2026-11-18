"""Per-agent checklist held entirely in tab state (no filesystem, no DB).

Extension-only: the only core import is AppHandler. The board is read back from
this app's own open tab via the injected context, mutated in memory, then
written back with _update_tabs under the same tab label so it survives the
per-turn context rebuild. No module globals, no cross-agent state, no I/O.
A clean tab-state helper is requested in proposals/_lib-requests.md
(gate owns apps/_lib/).
"""
from __future__ import annotations

import json
from typing import Optional

from apps._lib.interface import app_header, error_line, not_executed, status_open
from apps._lib.output import truncate_lines
from core.app.app_manager import AppHandler

_APP_ID = "task_board"
_VALID_OPS = ("show", "add", "done", "remove", "clear")
_DEFAULT_MAX_STEPS = 50
_HARD_MAX_STEPS = 50
_DEFAULT_MAX_STEP_CHARS = 200
_HARD_MAX_STEP_CHARS = 200
_MAX_TITLE_CHARS = 80
_SHOWN_STEPS = 20
_STEP_DISPLAY_CHARS = 160
_MAX_INTERFACE_LINES = 50
_MAX_INTERFACE_CHARS = 6000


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


def _read_tab_state(ctx, agent_id: str, tab_label: str) -> dict:
    """Re-read this app's own stored board from its tab (tab-authoritative)."""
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
        if not isinstance(stored, dict):
            continue
        result = stored.get("result")
        if isinstance(result, dict):
            return result
        if isinstance(stored.get("tasks"), list):
            return stored
    return {}


def _normalise_tasks(raw, max_steps: int, max_step_chars: int) -> tuple[list[dict], bool]:
    tasks: list[dict] = []
    truncated = False
    if not isinstance(raw, list):
        return tasks, truncated
    for item in raw:
        if len(tasks) >= max_steps:
            truncated = True
            break
        if isinstance(item, dict):
            text = _clean_str(item.get("text"), max_step_chars)
            done = bool(item.get("done"))
        else:
            text = _clean_str(item, max_step_chars)
            done = False
        if not text:
            continue
        tasks.append({"text": text, "done": done})
    return tasks, truncated


def _progress(tasks: list[dict]) -> tuple[int, int, str]:
    total = len(tasks)
    done_count = sum(1 for t in tasks if t.get("done"))
    next_text = next((str(t.get("text", "")) for t in tasks if not t.get("done")), "")
    return total, done_count, next_text


def execute_task_board(
    agent_id: str, params: dict, config: dict, live: dict,
) -> dict:
    op = str(params.get("op") or "show").lower()
    max_steps = _clamp_int(
        config.get("max_steps", _DEFAULT_MAX_STEPS), _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS
    )
    max_step_chars = _clamp_int(
        config.get("max_step_chars", _DEFAULT_MAX_STEP_CHARS),
        _DEFAULT_MAX_STEP_CHARS, 1, _HARD_MAX_STEP_CHARS,
    )

    stored_title = live.get("title")
    title = _clean_str(
        params.get("title") if params.get("title") is not None else stored_title,
        _MAX_TITLE_CHARS,
    ) or "Plan"
    tasks, truncated = _normalise_tasks(
        live.get("tasks") if isinstance(live.get("tasks"), list) else params.get("tasks"),
        max_steps, max_step_chars,
    )

    def done(ok, err="", **kw):
        total, done_count, next_text = _progress(tasks)
        result = {
            "success": ok, "op": op, "agent_id": agent_id, "title": title,
            "tasks": tasks, "total": total, "done_count": done_count,
            "next_text": next_text, "truncated": truncated, "error": err,
        }
        result.update(kw)
        result["past_action_summary"] = (
            f"task_board: {op} -> {done_count}/{total}, next={next_text[:60]}"
        ) if ok else f"task_board failed: {err}"
        return result

    if op not in _VALID_OPS:
        return done(False, f"Unknown op: {op!r} (want show|add|done|remove|clear)")

    if op == "add":
        text = _clean_str(params.get("task"), max_step_chars)
        if not text:
            return done(False, "task text is required for add")
        if len(tasks) >= max_steps:
            return done(False, f"Board full ({max_steps} steps)")
        tasks.append({"text": text, "done": False})
    elif op in ("done", "remove"):
        try:
            index = int(params.get("index"))
        except (TypeError, ValueError):
            return done(False, "index is required for done/remove")
        if index < 1 or index > len(tasks):
            return done(False, f"index {index} out of range (1-{len(tasks)})")
        if op == "done":
            tasks[index - 1]["done"] = True
        else:
            tasks.pop(index - 1)
    elif op == "clear":
        tasks = []
    # op == "show" — no mutation

    return done(True)


def generate_task_board_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    title = "Plan"
    tasks = []
    if isinstance(result, dict):
        title = str(result.get("title") or "Plan")
        if isinstance(result.get("tasks"), list):
            tasks = result["tasks"]
    else:
        title = str(params.get("title") or "Plan")
        if isinstance(params.get("tasks"), list):
            tasks = params["tasks"]

    total, done_count, next_text = _progress(tasks)
    lines = [
        app_header(_APP_ID, tab_label),
        status_open(),
        "",
        f"  Board: {title[:_MAX_TITLE_CHARS]}",
        f"  Progress: {done_count}/{total}",
    ]
    for i, t in enumerate(tasks[:_SHOWN_STEPS], 1):
        mark = "x" if t.get("done") else " "
        text = str(t.get("text", ""))[:_STEP_DISPLAY_CHARS]
        lines.append(f"  {i:>2}. [{mark}] {text}")
    if len(tasks) > _SHOWN_STEPS:
        lines.append(f"  ... ({len(tasks) - _SHOWN_STEPS} more steps)")
    lines.append(f"  Next: {next_text or '(none)'}")

    if isinstance(result, dict) and not result.get("success"):
        lines.append(error_line(result))
    elif not tasks and not isinstance(result, dict):
        lines.append(not_executed('Run execute with {"op":"add","task":"..."}.'))
    elif isinstance(result, dict) and result.get("truncated"):
        lines.append("  (board truncated to caps)")

    out, _, _, _ = truncate_lines(
        "\n".join(lines), max_lines=_MAX_INTERFACE_LINES, max_chars=_MAX_INTERFACE_CHARS
    )
    return out


class TaskBoardHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_task_board_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)
        live = _read_tab_state(getattr(self, "ctx", None), agent_id, tab_label or "")
        result = execute_task_board(agent_id, params, config, live)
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
            return result.get("past_action_summary") or f"task_board: {result.get('op', 'show')}"
        return f"task_board failed: {result.get('error', 'unknown error')}"
