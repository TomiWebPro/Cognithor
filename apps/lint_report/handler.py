"""Read-only linter/static-analysis log parser: normalized findings + an `ok` flag.

No subprocess, no execution. Input is explicit text or a path-guarded log file.
Only core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "lint_report"
_MAX_FINDINGS = 200
_MAX_FILES = 100
_MAX_LINES = 2000
_MAX_CHARS = 4000
_MAX_FILE_BYTES = 512 * 1024
_MAX_TEXT_CHARS = 40_000
_INTERFACE_MAX_LINES = 44
_INTERFACE_MAX_CHARS = 4_000

# severity ordering (lowest rank first) + short codes for the interface
_SEVERITIES = ("error", "warning", "convention", "refactor", "info")
_SEV_RANK = {s: i for i, s in enumerate(_SEVERITIES)}
_SEV_SHORT = {"error": "E", "warning": "W", "convention": "C", "refactor": "R", "info": "I"}

# ruff / flake8:  path:line:col: CODE message
_RE_RUFF = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+):\s*(?P<code>[A-Z]+\d+)\s+(?P<msg>.*)$"
)
# mypy:  path:line: error|warning|note: message  [code]
_RE_MYPY = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):\s*(?P<sev>error|warning|note):\s*(?P<msg>.*)$", re.I
)
# pylint:  path:line:col: ERROR|WARNING|INFO|CONVENTION|REFACTOR|FATAL: message (symbol)
_RE_PYLINT = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+):\s*"
    r"(?P<sev>ERROR|WARNING|INFO|CONVENTION|REFACTOR|FATAL):\s*(?P<msg>.*)$", re.I
)
# generic fallback:  path:line[:col]: message
_RE_GENERIC = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+)(?::(?P<col>\d+))?:\s*(?P<msg>.*)$"
)
_RE_TRAILING_CODE = re.compile(r"[\[(]([A-Za-z0-9_.-]+)[\])]\s*$")

# ruff/flake8 code-prefix -> severity
_CODE_SEV = {"E": "error", "F": "error", "W": "warning", "C": "convention", "I": "info"}
_PYLINT_SEV = {
    "error": "error", "fatal": "error", "warning": "warning",
    "convention": "convention", "refactor": "refactor", "info": "info",
}
_MYPY_SEV = {"error": "error", "warning": "warning", "note": "info"}
_KEYWORD_SEV = (
    ("fatal", "error"), ("critical", "error"), ("error", "error"),
    ("warn", "warning"), ("convention", "convention"), ("refactor", "refactor"),
    ("note", "info"), ("info", "info"),
)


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


def _fail(error: str, source: str = "") -> dict:
    return {
        "success": False,
        "error": error,
        "ok": False,
        "findings": [],
        "total": 0,
        "by_severity": {s: 0 for s in _SEVERITIES},
        "files": [],
        "top_hint": "",
        "format_used": "",
        "truncated": False,
        "source": source,
        "past_action_summary": f"lint_report failed: {error}",
    }


def _read_source(params: dict, cfg: dict, max_chars: int) -> tuple[str, str, bool]:
    """Return (text, source, truncated). Raises on path/IO errors."""
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, trunc, _ = truncate_text(text, max_chars=_MAX_TEXT_CHARS)
        return capped, "text", trunc

    raw_path = str(params.get("path") or "").strip()
    if not raw_path:
        raise ValueError("no input: pass text or a path-guarded log file")

    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    candidate = raw_path if os.path.isabs(raw_path) else os.path.join(wd, raw_path)
    resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
    with open(resolved, "rb") as fh:
        data = fh.read(_MAX_FILE_BYTES + 1)
    file_trunc = len(data) > _MAX_FILE_BYTES
    if b"\0" in data[:8192]:
        raise ValueError("log file appears to be binary (NUL byte found)")
    content = data[:_MAX_FILE_BYTES].decode("utf-8", errors="replace").replace("\0", "")
    capped, text_trunc, _ = truncate_text(content, max_chars=_MAX_TEXT_CHARS)
    return capped, "path", (file_trunc or text_trunc)


def _clean(value: str, max_chars: int) -> str:
    out, _, _ = truncate_text(str(value).strip(), max_chars=max_chars, marker="")
    return out


def _severity_from_keyword(msg: str) -> str:
    low = msg.lower()
    for word, sev in _KEYWORD_SEV:
        if re.search(r"\b" + re.escape(word), low):
            return sev
    return "info"


def _parse_line(line: str, fmt: str, max_chars: int) -> Optional[dict]:
    """Normalize one raw line into a finding, or None when unparseable."""
    row: Optional[dict] = None
    if fmt in ("ruff", "flake8"):
        m = _RE_RUFF.match(line)
        if m:
            code = m.group("code")
            row = {
                "file": m.group("file"), "line": int(m.group("line")),
                "col": int(m.group("col")), "code": code,
                "severity": _CODE_SEV.get(code[:1], "warning"),
                "message": m.group("msg"),
            }
    elif fmt == "mypy":
        m = _RE_MYPY.match(line)
        if m:
            msg = m.group("msg").strip()
            code_m = _RE_TRAILING_CODE.search(msg)
            code = code_m.group(1) if code_m else ""
            row = {
                "file": m.group("file"), "line": int(m.group("line")), "col": 0,
                "code": code, "severity": _MYPY_SEV.get(m.group("sev").lower(), "info"),
                "message": msg,
            }
    elif fmt == "pylint":
        m = _RE_PYLINT.match(line)
        if m:
            msg = m.group("msg").strip()
            code_m = _RE_TRAILING_CODE.search(msg)
            code = code_m.group(1) if code_m else ""
            row = {
                "file": m.group("file"), "line": int(m.group("line")),
                "col": int(m.group("col")), "code": code,
                "severity": _PYLINT_SEV.get(m.group("sev").lower(), "info"),
                "message": msg,
            }
    else:  # generic
        m = _RE_GENERIC.match(line)
        if m:
            msg = m.group("msg")
            row = {
                "file": m.group("file"), "line": int(m.group("line")),
                "col": int(m.group("col") or 0), "code": "",
                "severity": _severity_from_keyword(msg), "message": msg,
            }

    if row is None:
        return None
    row["file"] = _clean(row["file"], max_chars)
    row["message"] = _clean(row["message"], max_chars)
    row["code"] = _clean(row["code"], 40)
    if not row["file"]:
        return None
    return row


def _detect_format(lines: list[str]) -> str:
    # pylint lines also fit the mypy shape (file:line:col: SEVERITY: msg), so
    # check pylint first — the more specific pattern must win.
    counts = {"ruff": 0, "pylint": 0, "mypy": 0}
    for line in lines:
        if _RE_RUFF.match(line):
            counts["ruff"] += 1
        elif _RE_PYLINT.match(line):
            counts["pylint"] += 1
        elif _RE_MYPY.match(line):
            counts["mypy"] += 1
    best = max(counts, key=lambda k: counts[k])
    if counts[best] == 0:
        return "generic"
    return best


def _focus_hint(top: dict, max_chars: int) -> str:
    file = top["file"]
    needle = top.get("code") or (top.get("message", "").split() or [""])[0]
    glob = os.path.basename(file)
    hint = (
        "read_from_file " + json.dumps({"filePath": file}, ensure_ascii=False)
        + " | code_grep " + json.dumps(
            {"query": needle, "file_glob": glob, "context_lines": 2}, ensure_ascii=False,
        )
    )
    capped, _, _ = truncate_text(hint, max_chars=max_chars, marker="")
    return capped


def parse_lint_report(
    source: str,
    fmt: str = "auto",
    fail_on=None,
    max_findings: int = 60,
    max_files: int = 40,
    max_lines: int = 400,
    max_chars: int = 600,
) -> dict:
    all_lines = source.splitlines()
    lines = all_lines[:max_lines]
    lines_trunc = len(all_lines) > max_lines
    format_used = _detect_format(lines) if fmt == "auto" else fmt

    fail_set = set()
    if isinstance(fail_on, (list, tuple, set)):
        fail_set = {str(s).strip().lower() for s in fail_on if str(s).strip()}
    elif isinstance(fail_on, str):
        fail_set = {s.strip().lower() for s in fail_on.replace(",", " ").split()}

    parsed: list[dict] = []
    seen: set[tuple] = set()
    for line in lines:
        if not line.strip():
            continue
        row = _parse_line(line, format_used, max_chars)
        if row is None:
            continue
        key = (row["file"], row["line"], row["col"], row["code"], row["message"])
        if key in seen:
            continue
        seen.add(key)
        parsed.append(row)

    by_severity = {s: 0 for s in _SEVERITIES}
    for row in parsed:
        by_severity[row["severity"]] = by_severity.get(row["severity"], 0) + 1
    ok = not any(row["severity"] in fail_set for row in parsed)

    all_files = sorted({row["file"] for row in parsed})
    files = all_files[:max_files]
    files_trunc = len(all_files) > max_files

    parsed.sort(key=lambda r: (
        _SEV_RANK.get(r["severity"], 99), r["file"], r["line"], r["col"], r["code"],
    ))
    total = len(parsed)
    findings = parsed[:max_findings]
    findings_trunc = total > max_findings
    truncated = bool(lines_trunc or files_trunc or findings_trunc)

    top_hint = _focus_hint(findings[0], max_chars) if findings else ""
    counts = " ".join(f"{_SEV_SHORT[s]}={by_severity[s]}" for s in _SEVERITIES)
    summary = f"ok={str(ok).lower()} findings={total} ({counts})"

    result = {
        "success": True,
        "ok": ok,
        "findings": findings,
        "total": total,
        "by_severity": by_severity,
        "files": files,
        "top_hint": top_hint,
        "format_used": format_used,
        "truncated": truncated,
        "source": "text",
        "summary": summary,
        "past_action_summary": f"lint_report: {summary}" + (" (truncated)" if truncated else ""),
    }
    return result


def execute_lint_report(params: dict, cfg: dict, handler: Optional[AppHandler] = None) -> dict:
    max_findings = _coerce_int(params.get("max_findings", cfg.get("max_findings", 60)), 60, 1, _MAX_FINDINGS)
    max_files = _coerce_int(params.get("max_files", cfg.get("max_files", 40)), 40, 1, _MAX_FILES)
    max_lines = _coerce_int(params.get("max_lines", cfg.get("max_lines", 400)), 400, 1, _MAX_LINES)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 600)), 600, 1, _MAX_CHARS)

    op = str(params.get("op") or "parse").strip().lower()
    if op == "clear":
        cleared = {
            "success": True,
            "op": "clear",
            "ok": True,
            "findings": [],
            "total": 0,
            "by_severity": {s: 0 for s in _SEVERITIES},
            "files": [],
            "top_hint": "",
            "format_used": "",
            "truncated": False,
            "source": "",
            "summary": "cleared",
            "past_action_summary": "lint_report: cleared",
        }
        return cleared

    try:
        source, source_kind, source_trunc = _read_source(params, cfg, max_chars)
    except Exception as e:
        raw_path = str(params.get("path") or "")
        return path_error_result(e, raw_path) if raw_path else _fail(str(e))

    result = parse_lint_report(
        source,
        fmt=str(params.get("format") or "auto").strip().lower(),
        fail_on=params.get("fail_on", ["error"]),
        max_findings=max_findings,
        max_files=max_files,
        max_lines=max_lines,
        max_chars=max_chars,
    )
    result["source"] = source_kind
    result["truncated"] = bool(result.get("truncated")) or source_trunc
    if source_trunc and not result.get("truncated"):
        result["past_action_summary"] += " (truncated)"
    return result


def generate_lint_report_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("path") or (result or {}).get("path"):
        request_lines.append(f"  Path: {params.get('path') or (result or {}).get('path')}")
        if params.get("working_dir"):
            request_lines.append(f"  Working dir: {params.get('working_dir')}")
    elif params.get("text"):
        request_lines.append(f"  Input: text ({len(str(params['text']))} chars)")

    def success_lines(res: dict):
        lines = [
            f"  {res.get('summary', '')}",
            f"  Format: {res.get('format_used', '')}  Files: {len(res.get('files', []))}",
        ]
        if res.get("truncated"):
            lines.append("  (capped: lines/findings/files/chars)")
        rows = []
        for i, finding in enumerate(res.get("findings", []), 1):
            code = f"[{finding.get('code')}] " if finding.get("code") else ""
            rows.append(
                f"{i}. {finding.get('file', '')}:{finding.get('line', 0)}:"
                f"{finding.get('col', 0)} {code}{finding.get('message', '')}"
            )
        lines.append("")
        if not rows:
            lines.append("  (no findings — clean)")
            return lines
        preview, pre_trunc, _, _ = truncate_lines(
            "\n".join(rows), max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
        )
        lines.extend("  " + line for line in preview.splitlines())
        if res.get("top_hint"):
            lines.append("")
            lines.append(f"  Top: {res['top_hint']}")
        if pre_trunc:
            lines.append("  ... (rows truncated)")
        return lines

    return build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"text": "<linter output>"} or {"path": "lint.log"}.',
    )


class LintReportHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_lint_report_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_lint_report(params, cfg, self)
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
            return f"lint_report failed: {result.get('error', 'unknown error')}"
        return f"lint_report: ok={str(result.get('ok')).lower()} findings={result.get('total', 0)}"
