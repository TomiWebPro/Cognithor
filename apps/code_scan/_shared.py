from __future__ import annotations
from __future__ import annotations
"""code_scan shared core: constants, coercions, caps, source loading (split from handler.py, issue #349)."""
import ast, fnmatch, glob, json, math, os, re, sys, time
from collections import Counter
from typing import Optional
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import (PathAccessError, path_error_result, resolve_fs_path,
                                  service_path_error)

__all__ = [
    "DEF_MAX_CHARS",
    "DEF_MAX_FILES",
    "DEF_MAX_FIND",
    "EMPTY_HINT",
    "EXCLUDE",
    "HARD_MAX_CHARS",
    "HARD_MAX_FILES",
    "HARD_MAX_FIND",
    "MAX_BYTES",
    "MAX_LINES",
    "MAX_SRC",
    "MAX_TEXT",
    "SCAN_DEADLINE_S",
    "STDLIB",
    "_APP_ID",
    "_CODE_SEV",
    "_CONFUSABLES",
    "_DEFAULT_FAIL_ON",
    "_KEYWORD_SEV",
    "_MAGIC",
    "_MODES",
    "_MYPY_SEV",
    "_NESTED",
    "_OPS",
    "_POPULAR",
    "_PYLINT_SEV",
    "_RE_ASSIGN",
    "_RE_AWS",
    "_RE_BEARER",
    "_RE_DEP_LINE",
    "_RE_DIRECT",
    "_RE_GENERIC",
    "_RE_GITHUB",
    "_RE_JWT",
    "_RE_MYPY",
    "_RE_NO_UPPER",
    "_RE_PEM",
    "_RE_PLACEHOLDER",
    "_RE_PRERELEASE",
    "_RE_PYLINT",
    "_RE_QUOTED",
    "_RE_RUFF",
    "_RE_SLACK",
    "_RE_TRAIL",
    "_SEVS",
    "_SEV_ALIASES",
    "_SEV_RANK",
    "_ZERO",
    "_app_config_from",
    "_as_bool",
    "_at_floor",
    "_cap",
    "_capstr",
    "_cleared",
    "_coerce_float",
    "_coerce_int",
    "_collect_paths",
    "_command_hint",
    "_const",
    "_counts",
    "_fail",
    "_fail_set",
    "_finding",
    "_finish",
    "_focus",
    "_glob_anchor",
    "_has_magic",
    "_impact",
    "_load_units",
    "_norm_severity",
    "_parse_list",
    "_parse_obj",
    "_parse_units",
    "_read_direct",
    "_read_text_source",
    "_str_list",
    "_summary",
    "_verify",
]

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

def _coerce_int(v, d, lo, hi):
    try: n = int(v)
    except (TypeError, ValueError): n = d
    return max(lo, min(hi, n))
def _coerce_float(v, d, lo, hi):
    try: f = float(v)
    except (TypeError, ValueError): f = d
    return max(lo, min(hi, f))
def _as_bool(value, default: bool = False) -> bool:
    """Canonical local stand-in for apps._lib.params.as_bool (issue #181).

    Gate owns ``apps/_lib/``; delete this copy when the shared helper lands.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if not s:
            return default
        return s in ("1", "true", "yes", "y", "on")
    return bool(value)


def _cap(v, max_chars):
    if v is None: return "", False
    s = " ".join(str(v).split())
    out, tr, _ = truncate_text(s, max_chars=max_chars, marker="")
    return out, bool(tr)
def _capstr(v, max_chars=200): return _cap(v, max_chars)[0]
def _str_list(v):
    # Local stand-in until gate lands apps._lib.params.str_list (issue #131).
    if v is None: return []
    raw = list(v) if isinstance(v, (list, tuple, set)) else (v.replace("\n", ",").split(",") if isinstance(v, str) else [v])
    out = []
    for s in raw:
        s = str(s).strip()
        if s and s not in out: out.append(s)
    return out
def _parse_list(raw):
    if isinstance(raw, (list, tuple)): return list(raw)
    if isinstance(raw, str) and raw.strip():
        try: p = json.loads(raw)
        except (ValueError, TypeError): p = None
        return p if isinstance(p, list) else _str_list(raw)
    return []
def _parse_obj(raw):
    if isinstance(raw, dict): return dict(raw)
    if isinstance(raw, list): return raw
    if isinstance(raw, str) and raw.strip():
        try: p = json.loads(raw)
        except (ValueError, TypeError): return None
        return p if isinstance(p, (dict, list)) else None
    return {}
def _app_config_from(params, handler=None):
    cfg = params.get("_app_config")
    if isinstance(cfg, dict): return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict): return loaded
        except Exception: pass
    return {}
def _norm_severity(raw):
    s = str(raw or "").strip().lower()
    return (_SEV_ALIASES[s], True) if s in _SEV_ALIASES else ("medium", False)
def _at_floor(sev, floor): return _SEV_RANK.get(sev, 0) >= _SEV_RANK.get(floor, 0)
def _fail_set(params, cfg, mode):
    raw = params.get("fail_on", cfg.get("fail_on"))
    vals = _str_list(raw) if raw else []
    if not vals: vals = list(_DEFAULT_FAIL_ON[mode])
    return {_norm_severity(v)[0] for v in vals}
def _counts(rows):
    c = dict(_ZERO)
    for r in rows:
        s = r.get("severity", "low")
        if s in c: c[s] += 1
    return c
def _summary(mode, **kv):
    return f"code_scan {mode}: " + " ".join(f"{k}={v}" for k, v in kv.items() if v != "")
def _finding(**kv):
    f = {"severity": "medium", "rule": "", "file": "", "line": 0, "symbol": "", "message": "", "reason": ""}
    f.update(kv)
    return f
def _command_hint(*commands, max_chars):
    # Local stand-in until gate lands apps._lib.hints.command_hint (issue #132).
    # Each command is (app_id, params_dict); JSON-dump with ensure_ascii=False,
    # join with " | ", cap the raw string via truncate_text(marker="").
    hint = " | ".join(
        app_id + " " + json.dumps(params, ensure_ascii=False)
        for app_id, params in commands
    )
    capped, _, _ = truncate_text(hint, max_chars=max_chars, marker="")
    return capped


def _focus(row, max_chars):
    file = row.get("file", "")
    needle = row.get("rule") or (row.get("message", "").split() or [""])[0]
    return _command_hint(
        ("read_from_file", {"filePath": file}),
        ("code_grep", {"query": needle, "file_glob": os.path.basename(file)}),
        max_chars=max(300, max_chars),
    )
def _impact(row, max_chars):
    target = row.get("symbol") or _capstr(row.get("message", ""), 40)
    return _capstr(json.dumps({"target": target, "path": row.get("file", "")}, ensure_ascii=False), max(200, max_chars))
def _verify(name, version, max_chars):
    return _capstr("web_search " + json.dumps({"query": f"{name} {version} security advisory"}, ensure_ascii=False), max(200, max_chars))
def _finish(mode, findings, scanned, skipped, fail_on, floor, max_findings, max_chars, src_tr=False, extra=None):
    kept = [f for f in findings if _at_floor(f.get("severity", "low"), floor)]
    kept.sort(key=lambda f: (-_SEV_RANK.get(f.get("severity", "low"), 0), str(f.get("file", "")), int(f.get("line", 0) or 0)))
    cap_tr = len(kept) > max_findings
    rows = kept[:max_findings]
    clean = not any(r.get("severity") in fail_on for r in rows)
    res = {"success": True, "mode": mode, "op": "run", "clean": clean,
           "findings": rows, "finding_count": len(rows), "severity_counts": _counts(rows),
           "files_scanned": scanned, "skipped": skipped[:24], "top": rows[:5],
           "focus_hint": _focus(rows[0], max_chars) if rows and rows[0].get("file") else "",
           "impact_params": _impact(rows[0], max_chars) if rows else "",
           "verify_hint": "", "truncated": bool(cap_tr or src_tr),
           "past_action_summary": _summary(mode, findings=len(rows), clean=str(clean).lower())}
    if extra: res.update(extra)
    return res
def _fail(error, mode=""):
    return {"success": False, "error": error, "mode": mode, "clean": False,
            "findings": [], "finding_count": 0, "severity_counts": dict(_ZERO),
            "files_scanned": 0, "skipped": [], "top": [], "focus_hint": "",
            "impact_params": "", "verify_hint": "", "truncated": False,
            "past_action_summary": f"code_scan failed: {error}"}
def _cleared(mode):
    r = _fail("", mode)
    r.update({"success": True, "op": "clear", "clean": True,
              "past_action_summary": _summary(mode, op="clear", state="empty")})
    return r

# --------------------------------------------------------------------------- #
# path-guarded input
# --------------------------------------------------------------------------- #
def _read_text_source(
    params: dict,
    cfg: dict,
    *,
    text_cap: int,
    byte_cap: int | None = None,
    label: str = "file",
    no_input_error: str | None = None,
    join_working_dir: bool = False,
    trim_path: bool = True,
    strip_nul: bool = False,
    error_with_path: bool = False,
):
    """Inline-text-or-guarded-file source loader (issue #120).

    Local stand-in for the shared helper requested in
    ``proposals/_lib-requests.md``; builders may not edit ``apps/_lib/``.
    Returns ``(text, source, truncated, error)`` and never raises for a bad
    input, so each caller keeps its own error policy and result shape:

    * ``text_cap`` — ``truncate_text`` cap for inline text and decoded bytes.
    * ``byte_cap`` — bytes read (cap+1) before truncation; defaults to ``text_cap``.
    * ``label`` — noun used in the binary-file error message.
    * ``no_input_error`` — exact error text when neither text nor path is given.
    * ``join_working_dir`` — resolve relative paths under ``working_dir`` when true.
    * ``trim_path`` — strip surrounding whitespace from the path before resolving.
    * ``strip_nul`` — drop NUL bytes beyond the sniff window after decoding.
    * ``error_with_path`` — return ``(error, raw_path)`` instead of a bare error.
    """
    if byte_cap is None:
        byte_cap = text_cap
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, trunc, _ = truncate_text(text, max_chars=text_cap)
        return capped, "text", trunc, None
    raw = str(params.get("path") or "").strip() if trim_path else params.get("path", "")
    if not raw or not str(raw).strip():
        return "", "", False, ValueError(
            no_input_error or f"no input: pass text or a path-guarded {label}"
        )
    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    candidate = raw if os.path.isabs(raw) else (os.path.join(wd, raw) if join_working_dir else raw)
    try:
        resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
        # Issue #529: deny service-owned/credential paths before any byte read.
        _denied = service_path_error(resolved)
        if _denied:
            raise PathAccessError(_denied)
        with open(resolved, "rb") as fh:
            data = fh.read(byte_cap + 1)
        file_trunc = len(data) > byte_cap
        if b"\0" in data[:8192]:
            raise ValueError(f"{label} appears to be binary (NUL byte found)")
        content = data[:byte_cap].decode("utf-8", errors="replace")
        if strip_nul:
            content = content.replace("\0", "")
        capped, text_trunc, _ = truncate_text(content, max_chars=text_cap)
        return capped, "path", (file_trunc or text_trunc), None
    except Exception as e:
        return "", "path", False, (e, raw) if error_with_path else e


def _read_direct(params, cfg):
    text, source, tr, error = _read_text_source(
        params,
        cfg,
        text_cap=MAX_TEXT,
        byte_cap=MAX_BYTES,
        label="file",
        no_input_error="no input: pass text or a path-guarded path",
        join_working_dir=True,
        strip_nul=True,
    )
    if error is not None:
        raise error
    return text, source, tr
def _has_magic(s: str) -> bool:
    """True if s contains a glob metacharacter.

    Local stand-in until gate lands apps._lib.fs.has_glob_magic (issue #141).
    """
    return any(ch in s for ch in _MAGIC)


def _glob_anchor(pattern: str) -> tuple[str, str]:
    """Split a glob pattern into a non-glob anchor dir and a relative glob.

    Local stand-in until gate lands apps._lib.fs.split_glob_anchor (issue #141).
    """
    is_abs = pattern.startswith("/")
    parts = [p for p in pattern.replace("\\", "/").split("/") if p != ""]
    magic_at = len(parts)
    for i, part in enumerate(parts):
        if _has_magic(part):
            magic_at = i
            break
    anchor_parts = parts[:magic_at]
    rel = "/".join(parts[magic_at:])
    anchor = "/".join(anchor_parts)
    if is_abs:
        anchor = "/" + anchor
    if not anchor:
        anchor = "."
    return anchor, rel
def _collect_paths(patterns, cfg, base, issues, limit=None, deadline=None):
    """Collect candidate .py paths, stopping at ``limit`` or ``deadline``.

    Issue #162: the consolidated scanner (complexity_audit / dup_code_scan /
    dead_symbol_scan) used to walk the entire tree and only then apply the
    max_files cap in _load_units. The budget is now enforced inside both the
    glob and os.walk branches so a broad root returns promptly instead of
    stalling the human-driven simulator turn.
    """
    files, seen = [], set()
    def add(fp, pat=None):
        fp = os.path.normpath(fp)
        if not os.path.isfile(fp):
            return
        # Issue #177: re-validate every discovered file against the jail; the
        # non-glob anchor check alone lets `..` in a glob result escape it.
        try:
            resolve_fs_path(fp, app_config=cfg, default=base, must_exist=True, expect="file")
        except Exception as e:
            issues.append({"path": pat or fp, "reason": _capstr(f"Path outside allowed roots: {e}", 200)})
            return
        # Issue #529: deny service-owned/credential paths for collected files.
        _denied = service_path_error(os.path.realpath(fp))
        if _denied:
            issues.append({"path": pat or fp, "reason": _capstr(_denied, 200)})
            return
        if fp not in seen: seen.add(fp); files.append(fp)
    def stop():
        return ((limit is not None and len(files) >= limit)
                or (deadline is not None and time.monotonic() >= deadline))
    for pat in patterns:
        if stop(): break
        cand = pat if os.path.isabs(pat) else os.path.join(base, pat)
        if _has_magic(cand):
            anchor, rel = _glob_anchor(cand)
            try: root = resolve_fs_path(anchor, app_config=cfg, default=base, must_exist=True, expect="dir")
            except Exception as e: issues.append({"path": pat, "reason": _capstr(str(e), 160)}); continue
            if ".." in [p for p in rel.replace("\\", "/").split("/") if p]:
                issues.append({"path": pat, "reason": "glob pattern contains a parent-directory ('..') segment"})
                continue
            try:
                for fp in sorted(glob.glob(os.path.join(root, rel), recursive=True), key=str.lower):
                    if stop(): break
                    if os.path.isfile(fp): add(fp, pat)
            except Exception as e: issues.append({"path": pat, "reason": _capstr(str(e), 160)})
        else:
            try: resolved = resolve_fs_path(cand, app_config=cfg, default=base, must_exist=False)
            except Exception as e: issues.append({"path": pat, "reason": _capstr(str(e), 160)}); continue
            if os.path.isdir(resolved):
                for dp, dns, fns in os.walk(resolved, topdown=True, followlinks=False):
                    if stop(): break
                    dns[:] = sorted(d for d in dns if d not in EXCLUDE)
                    for n in sorted(fns, key=str.lower):
                        if stop(): break
                        if n.endswith(".py"): add(os.path.join(dp, n))
            elif os.path.isfile(resolved): add(resolved)
            else: issues.append({"path": pat, "reason": "path not found"})
    return files
def _load_units(params, cfg, max_files):
    """(units, skipped, truncated). units = [(label, code)]."""
    units, skipped, seen, issues = [], [], set(), []
    for s in _parse_list(params.get("sources_json")):
        if not isinstance(s, dict): continue
        label = str(s.get("name") or f"source{len(units) + 1}")
        code = s.get("code", "")
        if not isinstance(code, str) or label in seen: continue
        seen.add(label)
        capped, tr, _ = truncate_text(code, max_chars=MAX_SRC)
        units.append((label, capped))
        if tr: skipped.append({"path": label, "reason": "inline source truncated"})
    tr_files = len(units) >= max_files
    pats = _str_list(params.get("paths"))
    if not tr_files and pats:
        wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
        budget = max_files - len(units)
        deadline = time.monotonic() + SCAN_DEADLINE_S
        collected = _collect_paths(pats, cfg, wd, issues, limit=budget, deadline=deadline)
        for fp in collected[:budget]:
            label = os.path.relpath(fp, wd)
            try:
                if os.path.getsize(fp) > MAX_BYTES: skipped.append({"path": label, "reason": "oversized"}); continue
                with open(fp, "rb") as fh: data = fh.read(MAX_BYTES + 1)
                if b"\0" in data[:8192]: skipped.append({"path": label, "reason": "binary"}); continue
                code = data[:MAX_BYTES].decode("utf-8", errors="replace")
            except OSError as e: skipped.append({"path": label, "reason": f"unreadable: {type(e).__name__}"}); continue
            if label not in seen: seen.add(label); units.append((label, code))
        # A full collection budget or an expired deadline means more candidate
        # paths existed than were parsed -- surface that in the result's
        # `truncated` flag (src_tr -> truncated via _finish), never silently.
        if len(collected) >= budget or time.monotonic() >= deadline:
            tr_files = True
        skipped.extend(issues[:16])
    if not units:
        raise ValueError(issues[0]["reason"] if issues else "no input: pass sources_json or path(s)")
    return units[:max_files], skipped, tr_files
def _parse_units(units):
    parsed, skipped = [], []
    for label, code in units:
        try: tree = ast.parse(code)
        except SyntaxError as e:
            skipped.append({"path": label, "reason": f"syntax error: {e.msg}"}); continue
        parsed.append((label, tree, code))
    return parsed, skipped

# --------------------------------------------------------------------------- #
# lint
# --------------------------------------------------------------------------- #
def _const(node): return isinstance(node, ast.Constant)
