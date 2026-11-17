"""Read-only heuristic pre-commit diff reviewer.

Parse a unified diff (explicit text or a path-guarded file) and scan added
lines with deterministic, inspectable rules. No subprocess, no shell, no
writes, no network. Only core.app.app_manager.AppHandler and apps._lib.* are
imported.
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

_APP_ID = "diff_review"
_MAX_FINDINGS = 100
_MAX_FILES = 100
_MAX_LINES = 5000
_MAX_CHARS = 1000
_MAX_FILE_BYTES = 512 * 1024
_MAX_TEXT_CHARS = 40_000
_INTERFACE_MAX_LINES = 48
_INTERFACE_MAX_CHARS = 4_000

# severity ordering (high first) + short codes for the interface
_SEVERITIES = ("high", "medium", "low")
_SEV_RANK = {s: i for i, s in enumerate(_SEVERITIES)}
_SEV_SHORT = {"high": "H", "medium": "M", "low": "L"}

# rule id -> (severity, default reason)
_RULES = {
    "dangerous_call": ("high", "eval/exec/shell call in added code"),
    "validation_removed": ("high", "assert/raise/guard removed"),
    "signature_change": ("high", "public signature changed without a test"),
    "debug": ("medium", "debug print/logging in added code"),
    "bare_except": ("medium", "bare except catches everything"),
    "swallow": ("medium", "exception swallowed without handling"),
    "todo": ("low", "new TODO/FIXME marker"),
    "commented_code": ("low", "commented-out code left behind"),
}

_RE_DIFF_GIT = re.compile(r"^diff --git\s+a/(?P<a>.+?)\s+b/(?P<b>.+?)\s*$")
_RE_PLUS_FILE = re.compile(r"^\+\+\+\s+(?P<file>b/)?(?P<path>.+?)\s*$")
_RE_HUNK = re.compile(
    r"^@@\s+-(?P<old>\d+)(?:,(?P<oldc>\d+))?\s+\+(?P<new>\d+)(?:,(?P<newc>\d+))?\s+@@"
)
_RE_DEF = re.compile(
    r"^\s*(?:async\s+)?def\s+(?P<name>[A-Za-z_]\w*)\s*\((?P<params>.*)\)\s*(?:->.*)?:\s*$"
)
_RE_CLASS = re.compile(r"^\s*class\s+(?P<name>[A-Za-z_]\w*)\s*(?:\((?P<params>.*)\))?\s*:\s*$")
_RE_TEST_PATH = re.compile(r"(^|/)(tests?|spec|specs)(/|$)")
_RE_TEST_NAME = re.compile(r"(^|/)(test_[^/]+|[^/]+_test)\.py$")
_RE_BARE_EXCEPT = re.compile(r"^\s*except\s*:\s*$")
_RE_SWALLOW_HEAD = re.compile(r"^\s*except\b.*:\s*$")
_RE_SWALLOW_BODY = re.compile(r"^\s*(pass|\.\.\.)\s*(#.*)?$")
_RE_TODO = re.compile(r"TODO|FIXME|XXX|HACK")
_RE_DEBUG = re.compile(
    r"\bprint\s*\(|\blogging\.\w*debug\s*\(|\bconsole\.log\s*\("
)
_RE_DANGEROUS = re.compile(
    r"\beval\s*\(|\bexec\s*\(|\bos\.system\s*\(|\bsubprocess\.\w*shell\s*=\s*True"
    r"|\bPopen\s*\([^\n]*shell\s*=\s*True"
)
_RE_COMMENTED_CODE = re.compile(
    r"^\s*#\s*(def\s+|class\s+|import\s+|from\s+|[A-Za-z_]\w*\s*=[^=])"
)
_RE_VALIDATION = re.compile(r"\bassert\b|\braise\b|\bif\s+not\b")


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _as_list(value) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        raw = list(value)
    elif isinstance(value, str):
        raw = value.replace("\n", ",").split(",")
    else:
        return []
    out: list[str] = []
    for item in raw:
        s = str(item).strip().lower()
        if s:
            out.append(s)
    return out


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
        "ready": False,
        "findings": [],
        "by_severity": {s: 0 for s in _SEVERITIES},
        "finding_count": 0,
        "files": [],
        "test_touched": False,
        "focus_hint": "",
        "truncated": False,
        "source": source,
        "past_action_summary": f"diff_review failed: {error}",
    }


def _clean(value: str, max_chars: int) -> str:
    out, _, _ = truncate_text(str(value).strip(), max_chars=max_chars, marker="")
    return out


def _read_source(params: dict, cfg: dict) -> tuple[str, str, bool]:
    """Return (text, source, truncated). Raises on path/IO errors."""
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, trunc, _ = truncate_text(text, max_chars=_MAX_TEXT_CHARS)
        return capped, "text", trunc

    raw_path = str(params.get("path") or "").strip()
    if not raw_path:
        raise ValueError("no input: pass text or a path-guarded diff file")

    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    candidate = raw_path if os.path.isabs(raw_path) else os.path.join(wd, raw_path)
    resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
    with open(resolved, "rb") as fh:
        data = fh.read(_MAX_FILE_BYTES + 1)
    file_trunc = len(data) > _MAX_FILE_BYTES
    if b"\0" in data[:8192]:
        raise ValueError("diff file appears to be binary (NUL byte found)")
    content = data[:_MAX_FILE_BYTES].decode("utf-8", errors="replace").replace("\0", "")
    capped, text_trunc, _ = truncate_text(content, max_chars=_MAX_TEXT_CHARS)
    return capped, "path", (file_trunc or text_trunc)


def _is_test_file(path: str) -> bool:
    return bool(_RE_TEST_PATH.search(path) or _RE_TEST_NAME.search(path))


def _signature(line: str) -> Optional[tuple[str, str]]:
    """Return (name, normalized-params) for a def/class line, else None."""
    m = _RE_DEF.match(line)
    if m:
        return m.group("name"), re.sub(r"\s+", "", m.group("params"))
    m = _RE_CLASS.match(line)
    if m:
        return m.group("name"), re.sub(r"\s+", "", m.group("params") or "")
    return None


def _focus_hint(top: dict, max_chars: int) -> str:
    path = top["path"]
    needle = (top.get("snippet", "").split() or [top.get("rule", "")])[0]
    needle = re.sub(r"[^A-Za-z0-9_.]", "", needle)[:40] or top.get("rule", "")
    glob = os.path.basename(path)
    hint = (
        "read_from_file " + json.dumps({"filePath": path}, ensure_ascii=False)
        + " | code_grep " + json.dumps(
            {"query": needle, "file_glob": glob, "context_lines": 2}, ensure_ascii=False,
        )
    )
    capped, _, _ = truncate_text(hint, max_chars=max_chars, marker="")
    return capped


def parse_diff_review(
    source: str,
    fail_on=None,
    ignore_rules=None,
    max_findings: int = 40,
    max_files: int = 40,
    max_lines: int = 1500,
    max_chars: int = 300,
) -> dict:
    all_lines = source.splitlines()
    lines = all_lines[:max_lines]
    lines_trunc = len(all_lines) > max_lines

    fail_set = {"high"} if fail_on is None else set(_as_list(fail_on))
    ignore_set = set(_as_list(ignore_rules))

    findings: list[dict] = []
    files: list[str] = []
    seen_files: set[str] = set()
    test_touched = False
    files_trunc = False

    cur_path = ""
    new_line = 0
    old_line = 0
    pending_swallow: Optional[tuple[str, int, str]] = None
    # name -> (new-side line, normalized params, path)
    added_defs: dict[str, tuple[int, str, str]] = {}
    removed_defs: dict[str, tuple[int, str, str]] = {}

    def _note_file(path: str) -> None:
        if path not in seen_files:
            seen_files.add(path)
            if len(files) < max_files:
                files.append(path)
            else:
                files_trunc = True

    for raw in lines:
        # file/hunk headers
        m = _RE_DIFF_GIT.match(raw)
        if m:
            cur_path = m.group("b").strip()
            _note_file(cur_path)
            if _is_test_file(cur_path):
                test_touched = True
            pending_swallow = None
            continue
        m = _RE_PLUS_FILE.match(raw)
        if m:
            cur_path = m.group("path").strip()
            _note_file(cur_path)
            if _is_test_file(cur_path):
                test_touched = True
            pending_swallow = None
            continue
        m = _RE_HUNK.match(raw)
        if m:
            new_line = int(m.group("new"))
            old_line = int(m.group("old"))
            pending_swallow = None
            continue
        if raw.startswith("\\"):
            continue

        if raw.startswith("+"):
            content = raw[1:]
            # an `except ...:` head is a swallow only when the very next
            # added line is `pass`/`...`
            if pending_swallow is not None:
                p_path, p_line, p_head = pending_swallow
                if _RE_SWALLOW_BODY.match(content):
                    _add_finding(
                        findings, p_path, p_line, "swallow", max_chars, snippet=p_head,
                        reason="except block swallows the exception (pass/...)",
                    )
                pending_swallow = None
            sig = _signature(content)
            if sig:
                added_defs[sig[0]] = (new_line, sig[1], cur_path)
            if cur_path:
                _scan_added(content, cur_path, new_line, max_chars, findings)
            if _RE_SWALLOW_HEAD.match(content):
                pending_swallow = (cur_path, new_line, content)
            new_line += 1
        elif raw.startswith("-"):
            content = raw[1:]
            sig = _signature(content)
            if sig:
                removed_defs[sig[0]] = (old_line, sig[1], cur_path)
            if cur_path and _RE_VALIDATION.search(content):
                _add_finding(
                    findings, cur_path, max(1, new_line), "validation_removed",
                    max_chars, snippet=content,
                )
            pending_swallow = None
            old_line += 1
        elif raw.startswith(" "):
            new_line += 1
            old_line += 1
            pending_swallow = None

    # pair removed/added def/class lines with same name but different params
    for name, (ln, new_params, def_path) in added_defs.items():
        if name in removed_defs:
            _old_ln, old_params, _ = removed_defs[name]
            if old_params != new_params:
                severity = "medium" if test_touched else "high"
                reason = (
                    "public signature changed (a test file is in this diff)"
                    if test_touched else
                    "public signature changed with no test file in this diff"
                )
                _add_finding(
                    findings, def_path, ln, "signature_change", max_chars,
                    severity=severity, reason=reason,
                    snippet=f"{name}({new_params})",
                )

    findings = [f for f in findings if f["rule"] not in ignore_set]
    findings.sort(key=lambda f: (_SEV_RANK.get(f["severity"], 99), f["path"], f["line"], f["rule"]))
    total = len(findings)
    emitted = findings[:max_findings]
    findings_trunc = total > max_findings

    by_severity = {s: 0 for s in _SEVERITIES}
    for f in emitted:
        by_severity[f["severity"]] = by_severity.get(f["severity"], 0) + 1
    ready = not any(
        f["severity"] in fail_set or f["rule"] in fail_set for f in emitted
    )

    truncated = bool(lines_trunc or files_trunc or findings_trunc)
    focus_hint = _focus_hint(emitted[0], max_chars) if emitted else ""

    return {
        "success": True,
        "ready": ready,
        "findings": emitted,
        "by_severity": by_severity,
        "finding_count": total,
        "files": files,
        "test_touched": test_touched,
        "focus_hint": focus_hint,
        "truncated": truncated,
        "source": "text",
        "past_action_summary": (
            f"diff_review: findings={total} ready={str(ready).lower()} files={len(files)}"
            + (" (truncated)" if truncated else "")
        ),
    }


def _add_finding(
    findings: list[dict],
    path: str,
    line: int,
    rule: str,
    max_chars: int,
    reason: str | None = None,
    snippet: str = "",
    severity: str | None = None,
) -> None:
    sev = severity or _RULES[rule][0]
    why = reason or _RULES[rule][1]
    findings.append({
        "path": _clean(path, max_chars),
        "line": int(line),
        "rule": rule,
        "severity": sev,
        "reason": _clean(why, max_chars),
        "snippet": _clean(snippet, max_chars),
    })


def _scan_added(content: str, path: str, line: int, max_chars: int, findings: list[dict]) -> None:
    """Apply added-line rules to one '+' line."""
    stripped = content.strip()
    if not stripped:
        return
    if _RE_DANGEROUS.search(content):
        _add_finding(findings, path, line, "dangerous_call", max_chars, snippet=content)
    if _RE_DEBUG.search(content) and not stripped.startswith("#"):
        _add_finding(findings, path, line, "debug", max_chars, snippet=content)
    if _RE_BARE_EXCEPT.match(content):
        _add_finding(findings, path, line, "bare_except", max_chars, snippet=content)
    if _RE_TODO.search(content):
        _add_finding(findings, path, line, "todo", max_chars, snippet=content)
    if _RE_COMMENTED_CODE.match(content):
        _add_finding(findings, path, line, "commented_code", max_chars, snippet=content)


def execute_diff_review(params: dict, cfg: dict, handler: Optional[AppHandler] = None) -> dict:
    max_findings = _coerce_int(params.get("max_findings", cfg.get("max_findings", 40)), 40, 1, _MAX_FINDINGS)
    max_files = _coerce_int(params.get("max_files", cfg.get("max_files", 40)), 40, 1, _MAX_FILES)
    max_lines = _coerce_int(params.get("max_lines", cfg.get("max_lines", 1500)), 1500, 1, _MAX_LINES)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 300)), 300, 1, _MAX_CHARS)

    op = str(params.get("op") or "review").strip().lower()
    if op == "clear":
        return {
            "success": True,
            "op": "clear",
            "ready": True,
            "findings": [],
            "by_severity": {s: 0 for s in _SEVERITIES},
            "finding_count": 0,
            "files": [],
            "test_touched": False,
            "focus_hint": "",
            "truncated": False,
            "source": "",
            "past_action_summary": "diff_review: cleared",
        }

    try:
        source, source_kind, source_trunc = _read_source(params, cfg)
    except Exception as e:
        raw_path = str(params.get("path") or "")
        return path_error_result(e, raw_path) if raw_path else _fail(str(e))

    if "diff --git" not in source and "@@" not in source:
        return _fail("no unified diff found", source=source_kind)

    result = parse_diff_review(
        source,
        fail_on=params.get("fail_on", cfg.get("fail_on", ["high"])),
        ignore_rules=params.get("ignore_rules", cfg.get("ignore_rules", [])),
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


def generate_diff_review_interface(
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
        sev = res.get("by_severity", {})
        counts = " ".join(f"{_SEV_SHORT[s]}={sev.get(s, 0)}" for s in _SEVERITIES)
        lines = [
            f"  Ready: {'yes' if res.get('ready') else 'no'}  "
            f"Findings: {res.get('finding_count', 0)} ({counts})  "
            f"Files: {len(res.get('files', []))}  "
            f"TestTouched: {'yes' if res.get('test_touched') else 'no'}",
        ]
        if res.get("truncated"):
            lines.append("  (capped: lines/findings/files/chars)")
        rows = []
        for i, f in enumerate(res.get("findings", []), 1):
            rows.append(
                f"{i}. {f.get('path', '')}:{f.get('line', 0)} "
                f"[{f.get('severity', '')}] {f.get('rule', '')} — {f.get('reason', '')}"
            )
        lines.append("")
        if not rows:
            lines.append("  (no findings — clean diff)")
        else:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
            )
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        if res.get("focus_hint"):
            lines.append("")
            lines.append(f"  Focus: {res['focus_hint']}")
        return lines

    return build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"text": "<unified diff>"} or {"path": "change.diff"}.',
    )


class DiffReviewHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_diff_review_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_diff_review(params, cfg, self)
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
            return f"diff_review failed: {result.get('error', 'unknown error')}"
        return (
            f"diff_review: findings={result.get('finding_count', 0)} "
            f"ready={str(result.get('ready')).lower()} files={len(result.get('files', []))}"
        )
