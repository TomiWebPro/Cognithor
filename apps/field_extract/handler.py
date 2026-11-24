"""Offline, deterministic structured field extractor held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. The last
extraction pass (capped text + field specs + rows + CSV sketch) is echoed to
this app's own tab via _update_tabs under the same _tab_label so it survives
the per-turn context rebuild (the grounding_check/relevance_score
tab-authoritative pattern — issue #115; the module-local _STATE map is a
fallback only). No filesystem, network or shell I/O and no code execution.
Regex patterns are length-capped, run against bounded text, rejected when they
contain nested quantifiers/ambiguous alternation, and executed under a hard
wall-clock deadline that can interrupt a single catastrophic match (ReDoS lens,
issues #109 and #124).
"""
from __future__ import annotations

import json
import re
import signal
import threading
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "field_extract"
_OPS = {"extract", "clear"}

_DEFAULT_MAX_FIELDS = 20
_HARD_MAX_FIELDS = 40
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 40
_DEFAULT_MAX_TEXT = 8000
_HARD_MAX_TEXT = 20000
_DEFAULT_MAX_PATTERN = 200
_HARD_MAX_PATTERN = 500
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT_SECONDS = 2
_HARD_TIMEOUT_SECONDS = 10

_REGEX_INPUT_CAP = 4096     # few-KB cap on text handed to the regex engine
_TIMEOUT_ERROR = "regex execution timeout"

_INPUT_FIELD_CAP = 100      # hard cap on JSON list length before slicing
_NAME_CAP = 120
_LABEL_CAP = 200
_SNIPPET_CONTEXT = 40
_ROW_LINES = 44           # leaves headroom for the ~50-line interface cap
_INTERFACE_LINES = 50

# Reject quantified groups that themselves contain a quantifier or ambiguous
# alternation before handing a pattern to `re`. Broadened in #124 to catch
# (a|a)* / (a|aa)+ shapes that the old `[+*]`-only guard let through; the
# wall-clock deadline below is the backstop for shapes static vetting misses.
_NESTED_QUANT_RE = re.compile(r"\([^()]*(\+|\*|\{|\|)[^()]*\)(\+|\*|\{)")


class _RegexTimeout(Exception):
    """Internal: raised when the bounded-regex wall-clock budget is exhausted."""


def _raise_regex_timeout(signum, frame):
    raise _RegexTimeout()


def _regex_search(pattern, text, flags, deadline: float):
    """`re.search` with a real wall-clock deadline.

    On the main thread a one-shot SIGALRM timer interrupts the C regex engine
    itself, so a single catastrophic match cannot stall the agent turn. The
    previous handler/timer are restored in all cases. Off the main thread
    (signals are main-thread-only) the caller's cooperative deadline check and
    the bounded regex input are the mitigation.
    """
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _RegexTimeout()
    if threading.current_thread() is not threading.main_thread():
        return re.search(pattern, text, flags)
    old_handler = signal.getsignal(signal.SIGALRM)
    old_timer = signal.getitimer(signal.ITIMER_REAL)  # (delay, interval)
    try:
        signal.signal(signal.SIGALRM, _raise_regex_timeout)
        signal.setitimer(signal.ITIMER_REAL, remaining)
        return re.search(pattern, text, flags)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        signal.signal(signal.SIGALRM, old_handler or signal.SIG_DFL)
        if old_timer[0]:
            signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])


# Fallback only; tab state (rows_state param) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap_ex(value, max_chars: int):
    """Return (capped single-line text, was_truncated).

    Local stand-in until gate lands apps._lib.output.cap_field_ex (issue #142).
    """
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, tr


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_fields(params: dict, state: dict, max_fields: int, max_pattern_chars: int):
    """Return (fields, error, truncated)."""
    raw = params.get("fields_json")
    if raw not in (None, ""):
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            return None, "fields_json must be a valid JSON array of field specs", False
        if not isinstance(data, list):
            return None, "fields_json must be a JSON array of field specs", False
        if len(data) > _INPUT_FIELD_CAP:
            return None, f"fields_json has {len(data)} specs (max {_INPUT_FIELD_CAP})", False

        fields: list[dict] = []
        for i, item in enumerate(data[:max_fields], 1):
            if not isinstance(item, dict):
                return None, f"field spec #{i} must be an object", False
            name = _cap(item.get("name"), _NAME_CAP).strip()
            if not name:
                return None, f"field spec #{i} is missing a non-empty 'name'", False
            label = _cap(item.get("label") or name, _LABEL_CAP).strip() or name
            pattern_raw = item.get("pattern")
            pattern = ""
            if pattern_raw not in (None, ""):
                pattern = str(pattern_raw)
                if len(pattern) > max_pattern_chars:
                    return None, (
                        f"field '{name}' pattern too long "
                        f"({len(pattern)} chars, max {max_pattern_chars})"
                    ), False
                if _NESTED_QUANT_RE.search(pattern):
                    return None, (
                        f"field '{name}' pattern has nested quantifiers "
                        "(ReDoS risk); avoid constructs like (a+)+"
                    ), False
            fields.append({"name": name, "label": label, "pattern": pattern})
        return fields, "", len(data) > max_fields

    # No fields_json in this action: reuse fields seeded in tab state.
    seeded = state.get("fields") if isinstance(state.get("fields"), list) else []
    return [dict(f) for f in seeded if isinstance(f, dict)], "", False


def _extract_one(field: dict, text: str, flags: int, max_chars: int, row_label: str,
                 deadline: float):
    """Return (row_or_None, error, truncated)."""
    # Bound the text handed to the engine so one field cannot backtrack over the
    # whole (up to 20K char) passage. Snippets are drawn from the same slice so
    # match offsets stay meaningful (issue #124).
    search_text = text[:_REGEX_INPUT_CAP]
    input_capped = len(text) > len(search_text)
    # A label cue accepts both "Label: value" / "Label = value" and the bare
    # "Label value" form used by the SPEC's own example passage. The group
    # stops at a newline/comma/semicolon so one label yields one bounded value.
    pattern = field.get("pattern") or (
        re.escape(field.get("label") or field.get("name", ""))
        + r"\s*(?:[:=]\s*|\s+)([^\n,;]+)"
    )
    try:
        match = _regex_search(pattern, search_text, flags, deadline)
    except _RegexTimeout:
        return None, _TIMEOUT_ERROR, input_capped
    except re.error as exc:
        return None, f"bad regex for field '{field.get('name', '')}': {exc}", input_capped
    if not match:
        return None, "", input_capped
    try:
        raw = match.group(1) if (match.re.groups or 0) >= 1 else match.group(0)
    except (IndexError, re.error):
        raw = match.group(0)
    value, value_tr = _cap_ex(raw, max_chars)
    value = value.strip()
    if not value:
        return None, "", input_capped
    lo = max(0, match.start() - _SNIPPET_CONTEXT)
    hi = min(len(search_text), match.end() + _SNIPPET_CONTEXT)
    snippet, snippet_tr = _cap_ex(search_text[lo:hi], max_chars)
    name = field.get("name", "")
    row = {
        "row_id": f"{row_label}:{name}" if row_label else name,
        "field": name,
        "value": value,
        "snippet": snippet,
        "method": "pattern" if field.get("pattern") else "label",
    }
    return row, "", bool(value_tr or snippet_tr or input_capped)


def _csv_sketch(wide_row: dict) -> str:
    rows_json = json.dumps([wide_row], ensure_ascii=False)
    return json.dumps(
        {"rows_json": rows_json, "delimiter": ","},
        ensure_ascii=False,
    )


def execute_field_extract(params: dict, config: dict, state: dict):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    max_fields = _clamp_int(
        params.get("max_fields", config.get("max_fields", _DEFAULT_MAX_FIELDS)),
        _DEFAULT_MAX_FIELDS, 1, _HARD_MAX_FIELDS,
    )
    max_rows = _clamp_int(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_text = _clamp_int(
        params.get("max_text_chars", config.get("max_text_chars", _DEFAULT_MAX_TEXT)),
        _DEFAULT_MAX_TEXT, 1, _HARD_MAX_TEXT,
    )
    max_pattern = _clamp_int(
        params.get("max_pattern_chars", config.get("max_pattern_chars", _DEFAULT_MAX_PATTERN)),
        _DEFAULT_MAX_PATTERN, 1, _HARD_MAX_PATTERN,
    )
    max_chars = _clamp_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    timeout_seconds = _clamp_int(
        params.get("timeout_seconds",
                   config.get("timeout_seconds", _DEFAULT_TIMEOUT_SECONDS)),
        _DEFAULT_TIMEOUT_SECONDS, 1, _HARD_TIMEOUT_SECONDS,
    )

    op = str(params.get("op") or "extract").strip().lower()
    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op}"

    if not error and op == "clear":
        empty = {
            "has_executed": False, "last_op": "clear", "last_error": "",
            "text": "", "fields": [], "row_label": "", "case_sensitive": False,
            "rows": [], "wide_row": {}, "found_fields": [], "missing_fields": [],
            "coverage": "0/0", "field_count": 0, "row_count": 0,
            "csv_params": "", "truncated": False,
        }
        return {
            "success": True, "op": "clear", "row_label": "", "field_count": 0,
            "row_count": 0, "rows": [], "wide_row": {}, "found_fields": [],
            "missing_fields": [], "coverage": "0/0", "csv_params": "",
            "truncated": False,
            "past_action_summary": "field_extract: cleared",
            "_state": empty,
        }

    truncated = False
    text = ""
    fields: list[dict] = []
    row_label = ""
    case_sensitive = False
    field_count = 0
    rows: list[dict] = []
    wide_row: dict = {}
    found_fields: list[str] = []
    missing_fields: list[str] = []
    coverage = "0/0"
    csv_params = ""

    if not error:
        raw_text = params.get("text")
        if raw_text is None:
            raw_text = state.get("text", "")
        text, text_tr, _total = truncate_text(
            "" if raw_text is None else str(raw_text),
            max_chars=max_text, marker="",
        )
        truncated = truncated or text_tr
        if not text.strip():
            error = "text is required (non-empty) to extract fields"

    if not error:
        fields, parse_err, fields_tr = _parse_fields(
            params, state, max_fields, max_pattern)
        truncated = truncated or fields_tr
        if parse_err:
            error = parse_err
        elif not fields:
            error = "fields_json must be a non-empty JSON array of field specs"

    if not error:
        row_label = _cap(params.get("row_label", state.get("row_label", "")), _NAME_CAP)
        case_sensitive = bool(
            params.get("case_sensitive", state.get("case_sensitive", False)))
        flags = 0 if case_sensitive else re.IGNORECASE
        field_count = len(fields)

        # One wall-clock budget for all field matches in this pass. The
        # per-search check is cooperative; _regex_search supplies the hard
        # interrupt for a single runaway match (issue #124).
        deadline = time.monotonic() + timeout_seconds
        for field in fields:
            if time.monotonic() > deadline:
                error = _TIMEOUT_ERROR
                break
            row, ex_err, ex_tr = _extract_one(
                field, text, flags, max_chars, row_label, deadline)
            truncated = truncated or ex_tr
            if ex_err:
                error = ex_err
                break
            if row is None:
                missing_fields.append(field.get("name", ""))
                continue
            if len(rows) >= max_rows:
                truncated = True
                continue
            rows.append(row)
            found_fields.append(row["field"])

    if not error:
        if row_label:
            wide_row["row_label"] = row_label
        for row in rows:
            wide_row[row["field"]] = row["value"]
        coverage = f"{len(found_fields)}/{field_count}"
        csv_params = _csv_sketch(wide_row)

        result = {
            "success": True, "op": "extract", "row_label": row_label,
            "field_count": field_count, "row_count": len(rows), "rows": rows,
            "wide_row": wide_row, "found_fields": found_fields,
            "missing_fields": missing_fields, "coverage": coverage,
            "csv_params": csv_params, "truncated": bool(truncated),
            "past_action_summary": (
                f"field_extract: found={len(found_fields)}/{field_count} "
                f"missing={len(missing_fields)}"
            ),
        }
        result["_state"] = {
            "has_executed": True, "last_op": "extract", "last_error": "",
            "text": text, "fields": fields, "row_label": row_label,
            "case_sensitive": case_sensitive, "rows": rows,
            "wide_row": wide_row, "found_fields": found_fields,
            "missing_fields": missing_fields, "coverage": coverage,
            "field_count": field_count, "row_count": len(rows),
            "csv_params": csv_params, "truncated": bool(truncated),
        }
        return result

    summary = f"field_extract failed: {error}" if error else "field_extract: extract"
    return {
        "success": False, "op": op, "row_label": row_label,
        "field_count": field_count, "row_count": 0, "rows": [],
        "wide_row": {}, "found_fields": [], "missing_fields": [],
        "coverage": coverage, "csv_params": "", "truncated": bool(truncated),
        "error": error, "past_action_summary": summary,
        "_state": {
            "has_executed": True, "last_op": op, "last_error": error,
            "text": text, "fields": fields, "row_label": row_label,
            "case_sensitive": case_sensitive, "rows": [], "wide_row": {},
            "found_fields": [], "missing_fields": [], "coverage": "0/0",
            "field_count": 0, "row_count": 0, "csv_params": "",
            "truncated": bool(truncated),
        },
    }


def _render_rows(rows: list[dict]) -> list[str]:
    lines: list[str] = []
    for i, row in enumerate(rows[:_ROW_LINES], 1):
        lines.append(
            f"  {i}. {row.get('field', '')}: {row.get('value', '')} "
            f"— {row.get('snippet', '')}"
        )
    return lines


def generate_field_extract_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("rows_state") if isinstance(params.get("rows_state"), dict) else {}
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    rows = state.get("rows") if isinstance(state.get("rows"), list) else []
    coverage = _cap(state.get("coverage"), 60) or "0/0"
    missing = state.get("missing_fields") if isinstance(state.get("missing_fields"), list) else []
    missing_names = [_cap(m, _NAME_CAP) for m in missing[:8]]
    row_label = _cap(state.get("row_label"), _NAME_CAP)
    truncated = bool(state.get("truncated"))
    csv_params = _cap(state.get("csv_params"), 400)

    result = None
    if has_executed:
        result = {"success": not last_error, "error": last_error,
                  "rows": rows, "csv_params": csv_params}

    request_lines = [
        f"  Fields: {coverage}  Missing: {', '.join(missing_names) or '-'}",
    ]
    if row_label:
        request_lines.append(f"  Row label: {row_label}")
    if truncated:
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = _render_rows(res.get("rows", []))
        if res.get("csv_params"):
            lines.append(f"  CSV: {res['csv_params']}")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"text": "throughput 20%, latency 12 ms, '
        'released 2025-03", "fields_json": "[{\\"name\\":\\"throughput\\",'
        '\\"label\\":\\"throughput\\"},{\\"name\\":\\"latency\\"},'
        '{\\"name\\":\\"released\\"}]"}.',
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
            app_id = str(row.get("app_id") or "")
            label = str(row.get("tab_label") or "")
            raw = row.get("params")
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(params, dict) and isinstance(params.get("rows_state"), dict):
            return params["rows_state"]
    return {}


class FieldExtractHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_field_extract_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("rows_state")
        if not isinstance(state, dict) or not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _STATE.get(key, {})

        result = execute_field_extract(params, config=config, state=state)
        new_state = result.pop("_state", {})

        # Only adopt returned state when the op succeeded; errors leave the
        # authoritative tab state untouched (clean failure semantics).
        if result.get("success"):
            _STATE[key] = dict(new_state)
        else:
            new_state = dict(state)
            new_state["has_executed"] = True
            new_state["last_error"] = result.get("error", "")

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "rows_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"field_extract: {result.get('op', 'extract')}"
        )
