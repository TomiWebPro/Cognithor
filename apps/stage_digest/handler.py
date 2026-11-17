"""Collect the agent's open tabs into one compact digest (the observe side of workflow).

Extension-only: imports are limited to AppHandler + apps._lib.*. Live tabs are
read through the injected context: prefer a future ctx.list_open_tabs helper,
then mgr.list_open_apps, then the same read-only DB handle memory_search uses.
A supported apps/_lib/tabs.py + AppHandlerContext.list_open_tabs helper is
requested in proposals/_lib-requests.md; this app migrates to it unchanged.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_TABS = 15
_HARD_MAX_TABS = 30
_DEFAULT_MAX_CHARS = 6000
_HARD_MAX_CHARS = 12000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_SUMMARY_CHARS = 160
_INTERFACE_LINES = 50

_RECIPE_STAGES = {
    "search_read_edit_test": ["file_search", "read_from_file", "edit_file", "terminal"],
    "research": ["web_search", "fetch_url", "html_to_text", "source_notebook"],
}
_SUMMARY_KEYS = (
    "success", "status", "error", "match_count", "returned_count", "path",
    "file_path", "line_count", "tab_id", "exit_code", "step_count", "past_action_summary",
)
_HANDOFF_KEYS = (
    "success", "status", "error", "match_count", "returned_count", "path",
    "tab_id", "exit_code", "step_count", "past_action_summary",
)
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


def _norm_rows(raw) -> list[dict]:
    """Normalise an explicit `tabs` param into internal rows (pure/offline path)."""
    parsed = raw
    if isinstance(raw, str):
        if not raw.strip():
            return []
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return []
    if not isinstance(parsed, (list, tuple)):
        return []
    rows = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        app_id = _clean_str(item.get("app_id", ""), 64)
        if not app_id:
            continue
        res = item.get("result")
        if not isinstance(res, dict):
            last = item.get("last_result")
            res = last if isinstance(last, dict) else None
        rows.append({
            "app_id": app_id,
            "tab_label": _clean_str(item.get("tab_label") or item.get("label"), 80) or None,
            "result": res,
            "error": item.get("error"),
            "interface_text": _clean_str(item.get("interface_text", ""), 400),
        })
    return rows


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:  # sqlite3.Row and other mappings
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _live_rows(ctx, agent_id: str, max_tabs: int) -> Optional[list[dict]]:
    """Read open app tabs through the injected context, or None if unavailable."""
    if not agent_id:
        return None

    # 1. Supported helper once gate lands the requested core change.
    list_tabs = getattr(ctx, "list_open_tabs", None)
    if callable(list_tabs):
        try:
            rows = list_tabs(agent_id, max_tabs=max_tabs)
            if isinstance(rows, list):
                return _norm_rows(rows)
        except Exception:
            pass

    mgr = getattr(ctx, "_agent_app_mgr", None)
    records = None
    # 2. Route assumed by the proposal (if gate puts list_open_apps here).
    finder = getattr(mgr, "list_open_apps", None)
    if callable(finder):
        try:
            records = finder(agent_id)
        except Exception:
            records = None
    # 3. Fall back to the same read-only DB handle memory_search uses.
    if records is None:
        svc = getattr(mgr, "_svc", None)
        query = getattr(svc, "query", None)
        if callable(query):
            try:
                records = query(
                    "SELECT app_id, tab_label, params, interface_text FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, max(max_tabs, _HARD_MAX_TABS)),
                )
            except Exception:
                records = None
    if records is None:
        return None

    rows = []
    for rec in records:
        app_id = _clean_str(_field(rec, "app_id"), 64)
        # persistent system/note tabs are infrastructure, not pipeline stages
        if not app_id or app_id.startswith("__"):
            continue
        params = {}
        raw_params = _field(rec, "params")
        if raw_params:
            try:
                params = json.loads(raw_params) or {}
            except (ValueError, TypeError):
                params = {}
        if not isinstance(params, dict):
            params = {}
        res = params.get("result") or params.get("last_result")
        if not isinstance(res, dict):
            res = None
        rows.append({
            "app_id": app_id,
            "tab_label": _clean_str(_field(rec, "tab_label"), 80) or None,
            "result": res,
            "error": params.get("error"),
            "interface_text": _clean_str(_field(rec, "interface_text"), 400),
        })
    return rows


def _status_summary(row: dict) -> tuple[str, str]:
    res = row.get("result")
    err = row.get("error")
    if isinstance(res, dict):
        if res.get("success") is True:
            status = "ok"
        elif res.get("success") is False or res.get("error") or err:
            status = "error"
        else:
            status = "open"
        parts = []
        for key in _SUMMARY_KEYS:
            value = res.get(key)
            if value is None or value == "":
                continue
            parts.append(f"{key}={_clean_str(value, 80)}")
        summary = ", ".join(parts)
    elif err:
        status, summary = "error", _clean_str(err, _SUMMARY_CHARS)
    else:
        status, summary = "open", ""
    summary, _, _ = truncate_text(summary, max_chars=_SUMMARY_CHARS, marker="...")
    return status, summary


def _expected_ids(recipe: str, expected: str) -> list[str]:
    if recipe == "custom":
        ids = [x.strip() for x in str(expected or "").split(",")]
    else:
        ids = list(_RECIPE_STAGES.get(recipe, _RECIPE_STAGES["search_read_edit_test"]))
    out = []
    for app_id in ids:
        app_id = _clean_str(app_id, 64)
        if app_id and app_id not in out:
            out.append(app_id)
    return out


def execute_stage_digest(
    *,
    ctx=None,
    agent_id: str = "",
    recipe: str = "search_read_edit_test",
    expected: str = "",
    tabs=None,
    max_tabs=_DEFAULT_MAX_TABS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
) -> dict:
    max_tabs = _clamp_int(max_tabs, _DEFAULT_MAX_TABS, 1, _HARD_MAX_TABS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 200, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    if recipe not in ("search_read_edit_test", "research", "custom"):
        recipe = "search_read_edit_test"
    agent_id = _clean_str(agent_id, 64)

    # Explicit `tabs` wins (pure/offline path); then the live open-tab store.
    source = ""
    if tabs is not None:
        rows, source = _norm_rows(tabs), "tabs"
    elif agent_id:
        live = _live_rows(ctx, agent_id, max_tabs)
        if live is not None:
            rows, source = live, "agent_id"
    if not source:
        return {
            "success": False,
            "error": "No tab source: pass {'tabs': [...]} or {'agent_id': '...'} (the runner injects agent_id).",
            "past_action_summary": "stage_digest: no tab source",
        }

    deadline = time.monotonic() + timeout_seconds
    truncated = False
    if len(rows) > max_tabs:
        rows = rows[:max_tabs]
        truncated = True

    out_rows = []
    for row in rows:
        if time.monotonic() > deadline:
            truncated = True
            break
        status, summary = _status_summary(row)
        out_rows.append({
            "app_id": row["app_id"],
            "tab_label": row.get("tab_label"),
            "status": status,
            "summary": summary,
        })

    expected_ids = _expected_ids(recipe, expected)
    seen = {r["app_id"] for r in out_rows}
    present = [a for a in expected_ids if a in seen]
    missing = [a for a in expected_ids if a not in seen]

    digest_lines = [
        f"Recipe: {recipe}",
        f"Tabs: {len(out_rows)}" + (" (capped)" if truncated else ""),
        f"Expected: {','.join(expected_ids) or '(none)'}",
        f"Present: {','.join(present) or '(none)'}",
        f"Missing: {','.join(missing) or '(none)'}",
        "",
    ]
    for idx, row in enumerate(out_rows, start=1):
        label = f" ({row['tab_label']})" if row.get("tab_label") else ""
        digest_lines.append(f"{idx}. {row['app_id']}{label}  [{row['status']}]")
        if row["summary"]:
            digest_lines.append(f"     {row['summary']}")
    digest, digest_trunc, _ = truncate_text("\n".join(digest_lines), max_chars=max_chars)

    handoff_items = []
    for row in rows[:len(out_rows)]:
        key_result = {}
        res = row.get("result")
        if isinstance(res, dict):
            for key in _HANDOFF_KEYS:
                if key in res and res[key] is not None:
                    key_result[key] = res[key]
        handoff_items.append({
            "app_id": row["app_id"],
            "tab_label": row.get("tab_label"),
            "key_result": key_result,
        })
    handoff_json, handoff_trunc, _ = truncate_text(
        json.dumps(handoff_items, ensure_ascii=False, separators=(",", ":"), default=str),
        max_chars=max_chars,
    )
    truncated = truncated or digest_trunc or handoff_trunc
    missing_csv = ",".join(missing) or "(none)"

    return {
        "success": True,
        "recipe": recipe,
        "source": source,
        "agent_id": agent_id,
        "tab_count": len(out_rows),
        "tabs": out_rows,
        "present": present,
        "missing": missing,
        "digest": digest,
        "handoff_json": handoff_json,
        "truncated": truncated,
        "past_action_summary": (
            f"stage_digest: {len(out_rows)} tabs, missing={missing_csv}"
            + (" (truncated)" if truncated else "")
        ),
    }


def generate_stage_digest_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    recipe = params.get("recipe") or (result or {}).get("recipe") or "search_read_edit_test"
    request_lines = [f"  Recipe: {recipe}"]
    if params.get("agent_id"):
        request_lines.append(f"  Agent: {_clean_str(params.get('agent_id'), 64)}")
    if params.get("expected"):
        request_lines.append(f"  Expected: {_clean_str(params.get('expected'), 160)}")

    def success_lines(res: dict):
        lines = [
            f"  Recipe: {res.get('recipe', recipe)}",
            f"  Tabs: {res.get('tab_count', 0)}" + (" (capped)" if res.get("truncated") else ""),
            f"  Present: {','.join(res.get('present', [])) or '(none)'}",
            f"  Missing: {','.join(res.get('missing', [])) or '(none)'}",
        ]
        preview, _, _, _ = truncate_lines(res.get("digest", ""), max_lines=20, max_chars=4000)
        row_lines = [
            line for line in preview.splitlines()
            if line.strip() and not line.strip().startswith(
                ("Recipe:", "Tabs:", "Expected:", "Present:", "Missing:")
            )
        ]
        if row_lines:
            lines.append("")
            lines.extend(f"  {line}" for line in row_lines[:12])
        if res.get("handoff_json"):
            lines.append(f"  Handoff: {_clean_str(res.get('handoff_json'), 600)}")
        return lines

    text = build_interface(
        "stage_digest",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"agent_id": "..."} or {"tabs": [...]}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class StageDigestHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_stage_digest_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        result = execute_stage_digest(
            ctx=self.ctx,
            agent_id=params.get("agent_id") or "",
            recipe=params.get("recipe") or config.get("recipe") or "search_read_edit_test",
            expected=params.get("expected", "") or "",
            tabs=params.get("tabs"),
            max_tabs=params.get("max_tabs", config.get("max_tabs", _DEFAULT_MAX_TABS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "stage_digest",
                "tab_label": tab_label,
                "params": {"result": stored},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "stage_digest ran"
        return f"stage_digest failed: {result.get('error', 'unknown error')}"
