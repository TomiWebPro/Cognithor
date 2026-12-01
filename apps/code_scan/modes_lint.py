from __future__ import annotations
"""code_scan modes_lint: _lint_sev_from_keyword
_parse_lint_line
_detect_lint_format
run_lint (split from handler.py, issue #349)."""
import ast, fnmatch, glob, json, math, os, re, sys, time
from collections import Counter
from typing import Optional
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path

from apps.code_scan._shared import *  # noqa: F401,F403

def _lint_sev_from_keyword(msg):
    low = msg.lower()
    for word, sev in _KEYWORD_SEV:
        if re.search(r"\b" + re.escape(word), low): return sev
    return "info"
def _parse_lint_line(line, fmt, max_chars):
    row = None
    if fmt in ("ruff", "flake8"):
        m = _RE_RUFF.match(line)
        if m:
            code = m.group("code")
            row = {"file": m.group("file"), "line": int(m.group("line")), "col": int(m.group("col")), "code": code,
                   "severity": _CODE_SEV.get(code[:1], "warning"), "message": m.group("msg")}
    elif fmt == "mypy":
        m = _RE_MYPY.match(line)
        if m:
            msg = m.group("msg").strip(); cm = _RE_TRAIL.search(msg)
            row = {"file": m.group("file"), "line": int(m.group("line")), "col": 0,
                   "code": cm.group(1) if cm else "", "severity": _MYPY_SEV.get(m.group("sev").lower(), "note"), "message": msg}
    elif fmt == "pylint":
        m = _RE_PYLINT.match(line)
        if m:
            msg = m.group("msg").strip(); cm = _RE_TRAIL.search(msg)
            row = {"file": m.group("file"), "line": int(m.group("line")), "col": int(m.group("col")),
                   "code": cm.group(1) if cm else "", "severity": _PYLINT_SEV.get(m.group("sev").lower(), "info"), "message": msg}
    else:
        m = _RE_GENERIC.match(line)
        if m:
            row = {"file": m.group("file"), "line": int(m.group("line")), "col": int(m.group("col") or 0),
                   "code": "", "severity": _lint_sev_from_keyword(m.group("msg")), "message": m.group("msg")}
    if row is None or not row["file"]: return None
    for k, lim in (("file", max_chars), ("message", max_chars), ("code", 40)):
        row[k] = _capstr(row[k], lim)
    return row
def _detect_lint_format(lines):
    counts = {"ruff": 0, "pylint": 0, "mypy": 0}
    for line in lines:
        if _RE_RUFF.match(line): counts["ruff"] += 1
        elif _RE_PYLINT.match(line): counts["pylint"] += 1
        elif _RE_MYPY.match(line): counts["mypy"] += 1
    best = max(counts, key=lambda k: counts[k])
    return best if counts[best] else "generic"
def run_lint(params, cfg, mfiles, mf, mc, floor, fail_on):
    src, kind, tr = _read_direct(params, cfg)
    lines = src.splitlines()[:MAX_LINES]
    rules = _parse_obj(params.get("rules")) or {}
    fmt = str(rules.get("format", "auto")) if isinstance(rules, dict) else "auto"
    if fmt == "auto": fmt = _detect_lint_format(lines)
    findings = []
    for line in lines:
        r = _parse_lint_line(line, fmt, mc)
        if r:
            sev, _ = _norm_severity(r["severity"])
            findings.append(_finding(severity=sev, rule=r["code"] or fmt, file=r["file"],
                                     line=r["line"], message=r["message"], reason=r["message"]))
    return _finish("lint", findings, 1, [], fail_on, floor, mf, mc, tr, {"format_used": fmt, "source": kind})

# --------------------------------------------------------------------------- #
# sast
# --------------------------------------------------------------------------- #
