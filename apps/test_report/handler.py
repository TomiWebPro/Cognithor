"""Read-only test-log parser: counts + capped failing rows + an `ok` flag.

No subprocess, no execution. Input is explicit text or a path-guarded log file.
Only core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "test_report"
_MAX_FAILURES = 30
_MAX_SNIPPET_CHARS = 1000
_MAX_TEXT_CHARS = 20_000
_MAX_FILE_BYTES = 512 * 1024
_MAX_NAME_CHARS = 300
_INTERFACE_MAX_LINES = 30
_INTERFACE_MAX_CHARS = 4_000

# explicit summary counts (pytest "N passed", unittest "Ran N tests", etc.)
_RE_PASSED_N = re.compile(r"\b(\d+)\s+passed\b")
_RE_FAILED_N = re.compile(r"\b(\d+)\s+failed\b")
_RE_ERRORS_N = re.compile(r"\b(\d+)\s+errors?\b")
_RE_SKIPPED_N = re.compile(r"\b(\d+)\s+skipped\b")
_RE_RAN_N = re.compile(r"\bRan\s+(\d+)\s+test", re.I)
_RE_FAIL_SUMMARY = re.compile(r"\bFAILED\s*\(\s*failures\s*=\s*(\d+)(?:\s*,\s*errors\s*=\s*(\d+))?", re.I)

# individual result lines
_RE_PY_FAILED = re.compile(r'^\s*FAILED\s+(.+?)(?:\s+-\s+(.*))?$')
_RE_PY_ERROR = re.compile(r'^\s*ERROR\s+(.+?)(?:\s+-\s+(.*))?$')
_RE_PY_PASSED = re.compile(r'^\s*PASSED\s+(.+)$')
_RE_FAIL_COLON = re.compile(r'^\s*FAIL:\s*(.+)$')
_RE_GO_FAIL = re.compile(r'^\s*---\s+FAIL:\s*(.+)$')
_RE_GO_PASS = re.compile(r'^\s*---\s+PASS:\s*(.+)$')
_RE_GO_OK = re.compile(r'^\s*ok\s+\S+(?:\s+.*)?$')
_RE_SKIPPED = re.compile(r'^\s*SKIPPED\s*(?:\S.*)?$', re.I)
_RE_GENERIC_FAIL = re.compile(r'^\s*(?:FAIL|ERROR)\b', re.I)
_RE_GENERIC_PASS = re.compile(r'^\s*(?:PASS|OK)\b', re.I)
_RE_DECORATION = re.compile(r'^\s*[=]{3,}')
_RE_FAIL_PAREN = re.compile(r'^\s*FAILED\s*\(')


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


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


def _fail(error: str) -> dict:
    return {
        "success": False,
        "error": error,
        "passed": 0,
        "failed": 0,
        "errors": 0,
        "skipped": 0,
        "ok": False,
        "failures": [],
        "summary": "",
        "truncated": False,
        "past_action_summary": f"test_report failed: {error}",
    }


def _read_source(params: dict, cfg: dict, max_chars: int) -> tuple[str, bool]:
    """Return (text, truncated). Raises on path/IO errors."""
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, trunc, _ = truncate_text(text, max_chars=max_chars)
        return capped, trunc

    raw_path = params.get("path", "")
    if raw_path and str(raw_path).strip():
        max_bytes = _coerce_int(
            cfg.get("max_file_bytes", _MAX_FILE_BYTES), _MAX_FILE_BYTES, 1, _MAX_FILE_BYTES,
        )
        resolved = resolve_fs_path(raw_path, app_config=cfg, expect="file", must_exist=True)
        with open(resolved, "rb") as fh:
            data = fh.read(max_bytes + 1)
        file_trunc = len(data) > max_bytes
        if b"\0" in data[:8192]:
            raise ValueError("log file appears to be binary (NUL byte found)")
        text = data[:max_bytes].decode("utf-8", errors="replace")
        capped, trunc, _ = truncate_text(text, max_chars=max_chars)
        return capped, trunc or file_trunc

    raise ValueError("no input: pass text or a path-guarded log file")


def _snippet(lines: list[str], idx: int, max_chars: int) -> str:
    buf: list[str] = []
    for j in range(idx + 1, min(len(lines), idx + 7)):
        nxt = lines[j]
        if not nxt.strip() or not nxt[:1].isspace():
            break
        buf.append(nxt.strip())
    raw = "\n".join(buf)
    capped, _, _ = truncate_text(raw, max_chars=max_chars, marker=" ...[t]")
    return capped


def parse_test_report(text: str, max_failures: int, max_snippet_chars: int) -> dict:
    lines = text.splitlines()

    # Pass 1: explicit summary numbers win over counted result lines.
    summary_counts: dict[str, int] = {}
    for ln in lines:
        for key, pattern in (
            ("passed", _RE_PASSED_N),
            ("failed", _RE_FAILED_N),
            ("errors", _RE_ERRORS_N),
            ("skipped", _RE_SKIPPED_N),
        ):
            m = pattern.search(ln)
            if m:
                summary_counts[key] = int(m.group(1))
        m = _RE_FAIL_SUMMARY.search(ln)
        if m:
            summary_counts["failed"] = int(m.group(1))
            if m.group(2):
                summary_counts["errors"] = int(m.group(2))
        if _RE_RAN_N.search(ln) and "total" not in summary_counts:
            summary_counts["total"] = int(_RE_RAN_N.search(ln).group(1))

    # Pass 2: ordered failing rows + fallback counts from result lines.
    failures: list[dict] = []
    n_pass = n_fail = n_err = n_skip = 0
    found = bool(summary_counts)
    failure_cap_hit = False

    for idx, ln in enumerate(lines):
        if _RE_DECORATION.match(ln) or _RE_FAIL_PAREN.match(ln):
            continue

        name = reason = ""
        kind = ""
        m = _RE_PY_FAILED.match(ln)
        if m:
            kind = "failed"
            name, reason = m.group(1).strip(), (m.group(2) or "").strip()
        else:
            m = _RE_PY_ERROR.match(ln)
            if m:
                kind = "errors"
                name, reason = m.group(1).strip(), (m.group(2) or "").strip()
            else:
                m = _RE_FAIL_COLON.match(ln) or _RE_GO_FAIL.match(ln)
                if m:
                    kind = "failed"
                    name, reason = m.group(1).strip(), ""
                else:
                    m = _RE_SKIPPED.match(ln)
                    if m:
                        kind = "skipped"
                        n_skip += 1
                        found = True
                        continue
                    elif _RE_PY_PASSED.match(ln) or _RE_GO_PASS.match(ln) or _RE_GO_OK.match(ln):
                        n_pass += 1
                        found = True
                        continue
                    elif _RE_GENERIC_PASS.match(ln):
                        n_pass += 1
                        found = True
                        continue
                    elif _RE_GENERIC_FAIL.match(ln):
                        kind = "failed"
                        name, reason = ln.strip()[:_MAX_NAME_CHARS], ""

        if not kind:
            continue
        found = True
        if kind == "skipped":
            n_skip += 1
            continue
        if kind == "errors":
            n_err += 1
        else:
            n_fail += 1
        if len(failures) < max_failures:
            name, _, _ = truncate_text(name, max_chars=_MAX_NAME_CHARS, marker="")
            reason, _, _ = truncate_text(reason, max_chars=_MAX_NAME_CHARS, marker="")
            failures.append({
                "name": name,
                "reason": reason,
                "snippet": _snippet(lines, idx, max_snippet_chars),
            })
        else:
            failure_cap_hit = True

    if not found:
        return _fail("no test result lines found")

    passed = summary_counts.get("passed", n_pass)
    failed = summary_counts.get("failed", n_fail)
    errors = summary_counts.get("errors", n_err)
    skipped = summary_counts.get("skipped", n_skip)
    ok = failed == 0 and errors == 0
    summary = (
        f"passed={passed} failed={failed} errors={errors} skipped={skipped} ok={ok}"
    )
    return {
        "success": True,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "skipped": skipped,
        "ok": ok,
        "failures": failures,
        "summary": summary,
        "truncated": failure_cap_hit,
        "past_action_summary": f"test_report: {summary}" + (" (truncated)" if failure_cap_hit else ""),
    }


def execute_test_report(
    text: str = "",
    path: str = "",
    max_failures: int = 12,
    max_snippet_chars: int = 300,
    max_chars: int = 8000,
    app_config: Optional[dict] = None,
) -> dict:
    cfg = app_config if isinstance(app_config, dict) else {}
    fail_cap = _coerce_int(
        max_failures if max_failures is not None else cfg.get("max_failures", 12),
        12, 1, _MAX_FAILURES,
    )
    snippet_cap = _coerce_int(max_snippet_chars, 300, 1, _MAX_SNIPPET_CHARS)
    char_cap = _coerce_int(max_chars, 8000, 1, _MAX_TEXT_CHARS)

    try:
        source, text_trunc = _read_source(
            {"text": text, "path": path}, cfg, char_cap,
        )
    except Exception as e:
        return path_error_result(e, path) if path else _fail(str(e))

    result = parse_test_report(source, fail_cap, snippet_cap)
    if result.get("success"):
        result["truncated"] = bool(result.get("truncated")) or text_trunc
        if text_trunc and not result.get("truncated"):
            result["past_action_summary"] += " (truncated)"
    return result


def generate_test_report_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("path") or (result or {}).get("path"):
        request_lines.append(f"  Path: {params.get('path') or (result or {}).get('path')}")
    elif params.get("text"):
        request_lines.append(f"  Input: text ({len(str(params['text']))} chars)")

    def success_lines(res: dict):
        lines = [f"  {res.get('summary', '')}"]
        if res.get("truncated"):
            lines.append("  (capped: failures/text)")
        rows = []
        for i, f in enumerate(res.get("failures", []), 1):
            row = f"{i}. {f.get('name', '')} - {f.get('reason', '')}"
            if f.get("snippet"):
                row += f" [{str(f['snippet']).replace(chr(10), ' / ')}]"
            rows.append(row)
        lines.append("")
        if not rows:
            lines.append("  (no failing tests)")
            return lines
        preview, pre_trunc, _, _ = truncate_lines(
            "\n".join(rows), max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
        )
        lines.extend("  " + line for line in preview.splitlines())
        if pre_trunc:
            lines.append("  ... (rows truncated)")
        return lines

    return build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"text": "<test output>"} or {"path": "pytest.log"}.',
    )


class TestReportHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_test_report_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_test_report(
            text=params.get("text", ""),
            path=params.get("path", ""),
            max_failures=params.get("max_failures", 12),
            max_snippet_chars=params.get("max_snippet_chars", 300),
            max_chars=params.get("max_chars", 8000),
            app_config=cfg,
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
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
            return f"test_report failed: {result.get('error', 'unknown error')}"
        return f"test_report: {result.get('summary', '')}"
