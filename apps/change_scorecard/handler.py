"""Read-only deterministic pre-commit gate aggregator for the coding loop.

Given a capped ``results`` object mapping gate name -> that gate's own result
object (plus an optional flat ``gates`` list and ``flag_overrides``), normalize
every gate to pass/fail/unknown through a fixed extraction table, emit capped
rows, a ``blocking`` list, a ``ready`` flag and a ``<passed>/<scored>`` score,
plus ready-to-paste commit_message / git / read_from_file next actions.

A red scorecard is a valid finding -> success=True even when ready=False.
Deterministic, stdlib-only, tab-state only: no execution, no file/shell/network
I/O, no git operations, no secrets, no new shared helper. Only
core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines
from core.app.app_manager import AppHandler

_APP_ID = "change_scorecard"

_DEFAULT_MAX_GATES = 16
_MAX_GATES = 30
_DEFAULT_MAX_CHARS = 240
_MAX_CHARS = 500
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 6_000

# Built-in required set used when `required` is empty/absent. A required gate
# that is missing from the supplied results still counts as an unknown blocker
# (never a guessed pass).
_REQUIRED_DEFAULT = (
    "test_report", "flaky_detector", "lint_report", "secret_scan",
    "diff_review", "scope_guard", "dep_guard", "api_diff",
)

# Fixed extraction table: gate name -> the flag(s) that carry its verdict.
# A listed gate is normalized ONLY from its declared flag(s): a missing or
# non-bool flag is unknown with a reason. Unlisted gates use the generic flag
# fallback below. `test_coverage_map` / `error_path_audit` are listed with a
# single candidate flag so an absent flag stays unknown (as the spec requires).
_EXTRACTION = {
    "test_report": ("ok",),
    "flaky_detector": ("trustworthy_run",),
    "lint_report": ("ok",),
    "secret_scan": ("ok",),
    "diff_review": ("ready",),
    "scope_guard": ("clean",),
    "dep_guard": ("clean",),
    "api_diff": ("safe",),
    "assertion_audit": ("trustworthy",),
    "test_coverage_map": ("ok",),
    "error_path_audit": ("clean",),
}
_GENERIC_FLAGS = ("ok", "ready", "clean", "safe", "pass")

# Priority used for rows / blocking (most safety-critical first), then name.
_PRIORITY = {
    name: idx for idx, name in enumerate((
        "test_report", "flaky_detector", "test_coverage_map", "error_path_audit",
        "lint_report", "secret_scan", "diff_review", "scope_guard", "dep_guard",
        "api_diff", "assertion_audit",
    ))
}
_STATUS_RANK = {"fail": 0, "unknown": 1, "pass": 2}
_MARKS = {"pass": "v", "fail": "x", "unknown": "?"}

# "file.py:12" inside a free-text detail is enough to build a focus hint.
_FILE_LINE = re.compile(r"([^\s:]+?\.[A-Za-z0-9_]+):(\d+)")


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap(text, max_chars: int) -> tuple[str, bool]:
    s = "" if text is None else str(text)
    if len(s) <= max_chars:
        return s, False
    return s[:max_chars], True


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


def _json_hint(obj: dict, max_chars: int) -> str:
    return _cap(json.dumps(obj, ensure_ascii=False), max_chars)[0]


def _decode_object(raw, label: str) -> dict:
    """Decode an object param supplied inline or as a JSON string."""
    if raw in (None, ""):
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception as e:
            raise ValueError(f"invalid {label} JSON: {e}")
        if not isinstance(parsed, dict):
            raise ValueError(f"{label} must be an object")
        return parsed
    raise ValueError(f"{label} must be an object or a JSON string")


def _decode_list(raw, label: str) -> list:
    if raw in (None, ""):
        return []
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception as e:
            raise ValueError(f"invalid {label} JSON: {e}")
        if not isinstance(parsed, list):
            raise ValueError(f"{label} must be a list")
        return parsed
    raise ValueError(f"{label} must be a list or a JSON string")


def _detail_from(value: dict, max_chars: int) -> tuple[str, str, object, bool]:
    """Return (detail, file, line, char_capped) from a gate result object."""
    capped = False
    file = ""
    line = None
    detail_raw = value.get("detail")
    if isinstance(detail_raw, dict):
        text = (detail_raw.get("summary") or detail_raw.get("message")
                or detail_raw.get("text") or "")
        detail, capped = _cap(text, max_chars)
        file = detail_raw.get("file") or detail_raw.get("path") or ""
        line = detail_raw.get("line")
    elif detail_raw is not None:
        detail, capped = _cap(detail_raw, max_chars)
        match = _FILE_LINE.search(detail)
        if match:
            file, line = match.group(1), match.group(2)
    else:
        detail = ""
    if not file:
        file = value.get("file") or value.get("path") or ""
    if line is None:
        line = value.get("line")
    return detail, str(file or ""), line, capped


def _normalize_one(name: str, value, overrides: dict, max_chars: int) -> dict:
    """Normalize one gate result into a row dict. Never guesses a pass."""
    detail, file, line, capped = "", "", None, False
    if isinstance(value, bool):
        status = "pass" if value else "fail"
        reason = "boolean gate flag"
    elif not isinstance(value, dict):
        status, reason = "unknown", "gate result is not an object"
    else:
        detail, file, line, capped = _detail_from(value, max_chars)
        status = ""
        reason = ""
        flags = _EXTRACTION.get(name)
        if flags is not None:
            for flag in flags:
                if flag in value and isinstance(value[flag], bool):
                    status = "pass" if value[flag] else "fail"
                    reason = f"{flag}={str(value[flag]).lower()}"
                    break
            if not status:
                reason = "no boolean flag (" + "/".join(flags) + ")"
        else:
            explicit = str(value.get("status") or "").strip().lower()
            if explicit in ("pass", "fail", "unknown"):
                status = explicit
                reason = "explicit status"
            else:
                for flag in _GENERIC_FLAGS:
                    if flag in value and isinstance(value[flag], bool):
                        status = "pass" if value[flag] else "fail"
                        reason = f"{flag}={str(value[flag]).lower()}"
                        break
                if not status:
                    reason = "no recognized flag (" + "/".join(_GENERIC_FLAGS) + ")"
        if not status:
            status, reason = "unknown", reason or "unrecognized gate result"

    # flag_overrides are applied last (hand-judged gates win).
    if name in overrides and isinstance(overrides[name], bool):
        status = "pass" if overrides[name] else "fail"
        reason = "hand override"

    reason, r_cap = _cap(reason, max_chars)
    return {
        "gate": name,
        "status": status,
        "detail": detail,
        "reason": reason,
        "file": file,
        "line": line,
        "capped": bool(capped or r_cap),
    }


def _fail(error: str, op: str = "score") -> dict:
    return {
        "success": False,
        "error": error,
        "op": op,
        "gate_count": 0,
        "passed": 0,
        "failed": 0,
        "unknown": 0,
        "rows": [],
        "blocking": [],
        "ready": False,
        "score": "0/0",
        "commit_message_params": "",
        "git_hint": "",
        "focus_hint": "",
        "truncated": False,
        "past_action_summary": f"change_scorecard failed: {error}",
    }


def _clear_result() -> dict:
    result = _fail("")
    result["success"] = True
    result["op"] = "clear"
    result["past_action_summary"] = "change_scorecard: cleared"
    return result


def _sort_key(row: dict):
    return (
        _STATUS_RANK.get(row.get("status", "unknown"), 1),
        _PRIORITY.get(row.get("gate", ""), 100),
        row.get("gate", ""),
    )


def _build_result(params: dict, cfg: dict) -> dict:
    max_gates = _coerce_int(
        params.get("max_gates", cfg.get("max_gates", _DEFAULT_MAX_GATES)),
        _DEFAULT_MAX_GATES, 1, _MAX_GATES,
    )
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _MAX_CHARS,
    )

    results = _decode_object(params.get("results"), "results")
    flat = _decode_list(params.get("gates"), "gates")
    overrides = _decode_object(params.get("flag_overrides"), "flag_overrides")
    diff_stats = _decode_object(params.get("diff_stats"), "diff_stats")

    # Merge results (object) with the optional flat gates list. The flat list
    # overrides same-named object entries so an agent can correct a gate inline.
    combined: dict[str, object] = {}
    for key, value in results.items():
        name, _ = _cap(str(key).strip(), max_chars)
        if name:
            combined[name] = value
    for item in flat:
        if not isinstance(item, dict):
            raise ValueError("every gates[] row must be an object")
        name, _ = _cap(str(item.get("name") or "").strip(), max_chars)
        if not name:
            raise ValueError("every gates[] row needs a name")
        combined[name] = item
    if not combined:
        raise ValueError("no gate results: pass results={...} or gates=[{...}]")

    required = [str(n) for n in _decode_list(params.get("required"), "required")]
    if not required:
        required = list(_REQUIRED_DEFAULT)
    required_set = set(required)

    rows = [_normalize_one(name, value, overrides, max_chars)
            for name, value in combined.items()]
    # Missing required gates become explicit unknowns (blockers), never passes.
    present = {r["gate"] for r in rows}
    for name in required:
        if name not in present:
            rows.append(_normalize_one(
                name,
                {"detail": "required gate not supplied", "status": "unknown"},
                overrides, max_chars,
            ))

    # Cap to max_gates, keeping required gates first when over the cap.
    keep = [r for r in rows if r["gate"] in required_set]
    rest = [r for r in rows if r["gate"] not in required_set]
    selected = keep[:max_gates]
    selected += rest[:max(0, max_gates - len(selected))]
    gates_trunc = len(rows) > len(selected)
    rows = selected
    rows.sort(key=_sort_key)

    passed = sum(1 for r in rows if r["status"] == "pass")
    failed = sum(1 for r in rows if r["status"] == "fail")
    unknown = sum(1 for r in rows if r["status"] == "unknown")
    blocking = [r["gate"] for r in rows
                if r["gate"] in required_set and r["status"] != "pass"]
    blocking = blocking[:max_gates]
    ready = not blocking
    score = f"{passed}/{len(rows)}"

    secret_ok = False
    for row in rows:
        if row["gate"] == "secret_scan":
            secret_ok = row["status"] == "pass"
            break

    cm_params = {
        "text": diff_stats.get("diff_text") or diff_stats.get("text") or "",
        "secret_ok": secret_ok,
        "scope": diff_stats.get("scope") or diff_stats.get("subject") or "",
        "files": diff_stats.get("files", ""),
        "additions": diff_stats.get("additions", 0),
        "deletions": diff_stats.get("deletions", 0),
    }
    if not ready:
        cm_params["_note"] = "premature: scorecard not ready"
    commit_message_params = _json_hint(cm_params, max_chars * 3)

    if ready:
        subject = diff_stats.get("subject") or "chore: update"
        git_hint = _json_hint(
            {"command": "execute", "app_id": "git",
             "action": {"operation": "commit", "message": subject,
                        "confirm": True}},
            max_chars * 3,
        )
    else:
        git_hint, _ = _cap(
            "not ready: " + ", ".join(blocking) + " — no commit suggested",
            max_chars * 2,
        )

    focus_hint = ""
    for row in rows:
        if row["gate"] in blocking and row.get("file") and row.get("line") is not None:
            focus_hint = _json_hint(
                {"filePath": row["file"], "line": row["line"],
                 "offset": 0, "max_chars": 2000},
                max_chars * 3,
            )
            break
    if not focus_hint:
        focus_hint, _ = _cap(
            "no file/line on a blocking gate — inspect the blocking tab",
            max_chars,
        )

    truncated = gates_trunc or any(r["capped"] for r in rows)
    return {
        "success": True,
        "op": "score",
        "gate_count": len(rows),
        "passed": passed,
        "failed": failed,
        "unknown": unknown,
        "rows": [{k: r[k] for k in ("gate", "status", "detail", "reason")}
                 for r in rows],
        "blocking": blocking,
        "ready": ready,
        "score": score,
        "commit_message_params": commit_message_params,
        "git_hint": git_hint,
        "focus_hint": focus_hint,
        "truncated": truncated,
        "past_action_summary": (
            f"change_scorecard: score -> gates={len(rows)} pass={passed} "
            f"fail={failed} ready={str(ready).lower()}"
            + (" (truncated)" if truncated else "")
        ),
    }


def generate_change_scorecard_interface(
    params: dict, tab_label: Optional[str] = None, result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    def success_lines(res: dict):
        lines = [
            f"  Gates: {res.get('gate_count', 0)}  Pass: {res.get('passed', 0)}  "
            f"Fail: {res.get('failed', 0)}  Unknown: {res.get('unknown', 0)}  "
            f"Ready: {'yes' if res.get('ready') else 'no'}",
            f"  Score: {res.get('score', '0/0')}",
        ]
        if res.get("blocking"):
            lines.append(f"  Blocking: {', '.join(res['blocking'][:8])}")
        for row in res.get("rows", [])[:8]:
            mark = _MARKS.get(row.get("status", "unknown"), "?")
            suffix = f": {row['detail']}" if row.get("detail") else ""
            lines.append(
                f"  {mark} {row.get('gate', '')} — {row.get('status', '')}{suffix}"
            )
        nxt = res.get("git_hint") or res.get("focus_hint") or res.get("commit_message_params")
        if nxt:
            lines.append(f"  Next: {str(nxt)[:200]}")
        if res.get("truncated"):
            lines.append("  (capped: gates/rows/chars)")
        return lines

    interface = build_interface(
        _APP_ID,
        tab_label,
        [],
        result,
        success_lines,
        'Not executed yet. Execute with {"op":"score","results":'
        '{"test_report":{"ok":true},"secret_scan":{"ok":true}}}.',
    )
    capped, _, _, _ = truncate_lines(
        interface, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
    )
    return capped


class ChangeScorecardHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_change_scorecard_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        op = str(params.get("op") or "score").strip().lower()
        if op == "clear":
            result = _clear_result()
        elif op == "score":
            try:
                result = _build_result(params, cfg)
            except Exception as e:
                result = _fail(str(e))
        else:
            result = _fail(f"unknown op: {op}")

        # Only echo successful scorecards so a malformed/bad-op execute leaves
        # the tab's last good state untouched.
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [
                {
                    "app_id": _APP_ID,
                    "tab_label": tab_label,
                    "params": {"result": stored, "agent_id": params.get("agent_id", "")},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"change_scorecard failed: {result.get('error', 'unknown error')}"
        return (
            f"change_scorecard: {result.get('op', 'score')} -> "
            f"gates={result.get('gate_count', 0)} pass={result.get('passed', 0)} "
            f"fail={result.get('failed', 0)} "
            f"ready={str(result.get('ready', False)).lower()}"
        )
