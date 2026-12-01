"""code_scan - read-only unified static-analysis gate (SPLIT A survivor).

Folds lint_report / sast_scan / secret_scan / complexity_audit / dup_code_scan /
dead_symbol_scan / dep_guard / dependency_audit into ONE app (mode param:
lint|sast|secret|complexity|clones|dead|imports|deps). One cap/coercion front
end, one path-guarded source loader, one AST parser, one fixed severity scale
(critical/high/medium/low + alias table) and one renderer. Tab-state echo;
stdlib only; no execution, no writes, no network.
"""
from __future__ import annotations
import ast, fnmatch, glob, json, math, os, re, sys, time
from collections import Counter
from typing import Optional
from apps._lib.interface import build_interface, action_summary
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "code_scan"
_MODES = ("lint", "sast", "secret", "complexity", "clones", "dead", "imports", "deps")
_OPS = ("run", "list", "clear")
_SEVS = ("critical", "high", "medium", "low")
_SEV_RANK = {"critical": 3, "high": 2, "medium": 1, "low": 0}
_ZERO = {s: 0 for s in _SEVS}
# Fixed alias fold: unknown -> medium with a reason, never a guessed critical.
_SEV_ALIASES = {"critical": "critical", "blocker": "critical", "fatal": "critical", "leak": "critical", "secret": "critical", "high": "high", "error": "high", "medium": "medium", "warning": "medium", "warn": "medium", "convention": "medium", "low": "low", "info": "low", "note": "low", "minor": "low", "refactor": "low"}
_DEFAULT_FAIL_ON = {"lint": ["critical", "high"], "sast": ["critical", "high"],
                    "secret": list(_SEVS), "complexity": ["critical", "high"],
                    "clones": list(_SEVS), "dead": ["critical", "high"],
                    "imports": list(_SEVS), "deps": list(_SEVS)}
DEF_MAX_FIND = 60; HARD_MAX_FIND = 200
DEF_MAX_FILES = 60; HARD_MAX_FILES = 300
DEF_MAX_CHARS = 240; HARD_MAX_CHARS = 1000
MAX_TEXT = 40_000; MAX_SRC = 12_000; MAX_BYTES = 512 * 1024; MAX_LINES = 2000
# #221: local stand-in for gate-owned apps/_lib/scan.py::collect_source_paths.
# This is the canonical exclude set; gate owns the shared copy (see
# proposals/_lib-requests.md). _collect_paths already enforces max_files and
# the deadline *during* both the glob and os.walk branches.
EXCLUDE = {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".tox", "dist", "build"}
# Issue #162: backstop deadline (seconds) for filesystem path collection. The
# primary guard is the max_files early-stop; this only catches trees with huge
# directory counts but few matches. Generous enough not to affect normal scans.
SCAN_DEADLINE_S = 5.0
_MAGIC = ("*", "?", "[")
STDLIB = set(sys.stdlib_module_names) | {"sys", "os", "re", "json", "ast", "math", "typing"}
EMPTY_HINT = ('Not executed yet. Run execute with {"mode":"sast","sources_json":"[{\\"name\\":\\"x.py\\",\\"code\\":\\"eval(x)\\"}]"} or {"mode":"lint","text":"a.py:1:1: F401 unused import"}.')

# lint log shapes
_RE_RUFF = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+):\s*(?P<code>[A-Z]+\d+)\s+(?P<msg>.*)$")
_RE_MYPY = re.compile(r"^(?P<file>.+?):(?P<line>\d+):\s*(?P<sev>error|warning|note):\s*(?P<msg>.*)$", re.I)
_RE_PYLINT = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+):\s*(?P<sev>ERROR|WARNING|INFO|CONVENTION|REFACTOR|FATAL):\s*(?P<msg>.*)$", re.I)
_RE_GENERIC = re.compile(r"^(?P<file>.+?):(?P<line>\d+)(?::(?P<col>\d+))?:\s*(?P<msg>.*)$")
_RE_TRAIL = re.compile(r"[\[(]([A-Za-z0-9_.-]+)[\])]\s*$")
_CODE_SEV = {"E": "error", "F": "error", "W": "warning", "C": "convention", "I": "info"}
_PYLINT_SEV = {"error": "error", "fatal": "fatal", "warning": "warning", "convention": "convention", "refactor": "refactor", "info": "info"}
_MYPY_SEV = {"error": "error", "warning": "warning", "note": "note"}
_KEYWORD_SEV = (("fatal", "fatal"), ("error", "error"), ("warn", "warning"), ("convention", "convention"), ("refactor", "refactor"), ("note", "note"), ("info", "info"))

# secret shapes
_RE_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", re.I)
_RE_AWS = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_RE_SLACK = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")
_RE_GITHUB = re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{16,}\b")
_RE_BEARER = re.compile(r"\bBearer\s+([A-Za-z0-9._~+/=-]{10,})", re.I)
_RE_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_RE_ASSIGN = re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|token|access[_-]?key|private[_-]?key)\b\s*[:=]\s*['\"]?([^\s'\";,]+)")
_RE_QUOTED = re.compile(r"['\"]([A-Za-z0-9+/=_\-]{12,256})['\"]")
_RE_PLACEHOLDER = re.compile(r"(?i)(example|dummy|placeholder|sample|test|xxx+|<[^>]+>|\$\{|\{\{|redacted|changeme)")

# dependency hygiene shapes
_CONFUSABLES = str.maketrans({"0": "o", "1": "l", "3": "e", "5": "s", "@": "a"})
_POPULAR = {"requests", "django", "flask", "numpy", "pandas", "selenium", "pytest", "urllib3", "setuptools", "cryptography", "pillow", "scipy", "boto3", "react", "express", "lodash", "axios", "beautifulsoup4", "click"}
_RE_DEP_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*)$")
_RE_NO_UPPER = re.compile(r"^\s*(?:>=|~=|~|>)\s*[^,;<\s]+")
_RE_DIRECT = re.compile(r"^(?:git\+|git@|https?://|file:|svn\+|hg\+)", re.I)
_RE_PRERELEASE = re.compile(r"(?:a|b|rc|alpha|beta|dev)\d+\b", re.I)
_NESTED = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)

# --------------------------------------------------------------------------- #
# shared helpers

from apps.code_scan.modes_lint import run_lint
from apps.code_scan.modes_sast import run_sast
from apps.code_scan.modes_secret import run_secret
from apps.code_scan.modes_complexity import run_complexity
from apps.code_scan.modes_clones import run_clones
from apps.code_scan.modes_dead import run_dead
from apps.code_scan.modes_imports import run_imports
from apps.code_scan.modes_deps import run_deps
from apps.code_scan._shared import (
    _APP_ID, _MODES, _OPS, _SEVS, _ZERO, DEF_MAX_FIND, HARD_MAX_FIND,
    DEF_MAX_FILES, HARD_MAX_FILES, DEF_MAX_CHARS, HARD_MAX_CHARS,
    EMPTY_HINT, _app_config_from, _capstr, _cleared, _coerce_int, _fail,
    _fail_set, _summary,
)
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines
from apps._lib.path_guard import path_error_result
from core.app.app_manager import AppHandler

def _render(result, max_chars=240):
    mode = result.get("mode", ""); out = []
    c = result.get("severity_counts", _ZERO)
    out.append(f"  Mode: {mode}  Clean: {'yes' if result.get('clean') else 'no'}  "
               f"Findings: {result.get('finding_count', 0)} "
               f"(C{c.get('critical', 0)}/H{c.get('high', 0)}/M{c.get('medium', 0)}/L{c.get('low', 0)})  "
               f"Files: {result.get('files_scanned', 0)}")
    rows = result.get("findings", [])[:14]
    if not rows: out.append("  (no findings - clean)")
    for f in rows:
        where = f"{f.get('file', '')}:{f.get('line', 0)}" if f.get("file") else f.get("symbol", "") or "-"
        out.append(f"  {where} [{f.get('severity', '')}] {f.get('rule', '')} - " f"{f.get('message', '')}")
    if result.get("focus_hint"): out.append("  Next: " + _capstr(result.get("focus_hint"), 300))
    if result.get("impact_params"): out.append("  Impact: " + _capstr(result.get("impact_params"), 300))
    if result.get("verify_hint"): out.append("  Verify: " + _capstr(result.get("verify_hint"), 300))
    if result.get("skipped"): out.append(f"  Skipped: {len(result['skipped'])}")
    if result.get("truncated"): out.append("  (capped: files/findings/rows/chars)")
    return out
def generate_code_scan_interface(params, tab_label=None):
    result = params.get("result") or params.get("last_result")
    mode = params.get("mode") or (result or {}).get("mode", "")
    request_lines = []
    # Issue #500: cap each model-controlled request field separately.
    if mode: request_lines.append(f"  Mode: {truncate_text(str(mode), max_chars=200, marker='...')[0]}")
    if params.get("path") or (result or {}).get("path"):
        raw_path = params.get('path') or (result or {}).get('path')
        request_lines.append(f"  Path: {truncate_text(str(raw_path), max_chars=200, marker='...')[0]}")
    elif params.get("text"):
        request_lines.append(f"  Input: text ({len(str(params['text']))} chars)")
    rendered = build_interface(_APP_ID, tab_label, request_lines, result, _render, EMPTY_HINT)
    out, _tr, _l, _c = truncate_lines(rendered, max_lines=50, max_chars=8000)
    return out
_MODES_FN = {"lint": run_lint, "sast": run_sast, "secret": run_secret, "complexity": run_complexity,
             "clones": run_clones, "dead": run_dead, "imports": run_imports, "deps": run_deps}
def execute_code_scan(params, cfg, handler=None):
    mode = str(params.get("mode") or "").strip().lower()
    if mode not in _MODES: return _fail(f"unknown mode {mode!r} (want " + ",".join(_MODES) + ")", mode)
    op = str(params.get("op") or "run").strip().lower()
    if op not in _OPS: return _fail(f"unknown op {op!r} (want run|list|clear)", mode)
    if op == "clear": return _cleared(mode)
    if op == "list":
        r = _cleared(mode); r["op"] = "list"; r["past_action_summary"] = _summary(mode, op="list", state="empty")
        return r
    mf = _coerce_int(params.get("max_findings", cfg.get("max_findings", DEF_MAX_FIND)), DEF_MAX_FIND, 1, HARD_MAX_FIND)
    mfiles = _coerce_int(params.get("max_files", cfg.get("max_files", DEF_MAX_FILES)), DEF_MAX_FILES, 1, HARD_MAX_FILES)
    mc = _coerce_int(params.get("max_chars", cfg.get("max_chars", DEF_MAX_CHARS)), DEF_MAX_CHARS, 1, HARD_MAX_CHARS)
    floor = str(params.get("severity_floor", cfg.get("severity_floor", "low"))).lower()
    if floor not in _SEVS: floor = "low"
    fail_on = _fail_set(params, cfg, mode)
    try:
        return _MODES_FN[mode](params, cfg, mfiles, mf, mc, floor, fail_on)
    except Exception as e:
        if params.get("path") or params.get("paths"): return path_error_result(e, params.get("path") or params.get("paths"))
        return _fail(str(e), mode)

class CodeScanHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return generate_code_scan_interface(params, tab_label=tab_label)
    def execute(self, params):
        cfg = _app_config_from(params, self)
        result = execute_code_scan(params, cfg, self)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{"app_id": _APP_ID, "tab_label": tab_label, "params": {"result": stored, "agent_id": params.get("agent_id", "")}}]
        return result
    def get_action_summary(self, params, result):
        return action_summary(result, "code_scan", _summary(result.get("mode", ""), findings=result.get("finding_count", 0), clean=str(result.get("clean")).lower()))
