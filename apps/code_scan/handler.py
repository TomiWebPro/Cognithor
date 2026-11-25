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
from apps._lib.interface import build_interface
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
# --------------------------------------------------------------------------- #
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
def _call_name(func):
    if isinstance(func, ast.Name): return func.id
    if isinstance(func, ast.Attribute):
        parts = [func.attr]
        cur = func.value
        while isinstance(cur, ast.Attribute): parts.append(cur.attr); cur = cur.value
        if isinstance(cur, ast.Name): parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""
def _const(node): return isinstance(node, ast.Constant)
def _snippet(text, lineno, max_chars):
    lines = text.splitlines()
    if not lines or lineno < 1: return ""
    return _capstr(lines[min(lineno, len(lines)) - 1].strip(), max_chars)
def _enclosing(tree, lineno):
    best = ""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if getattr(node, "lineno", 0) <= lineno <= getattr(node, "end_lineno", lineno):
                if len(node.name) >= len(best): best = node.name
    return best
def run_sast(params, cfg, mfiles, mf, mc, floor, fail_on):
    units, skipped, tr = _load_units(params, cfg, mfiles)
    parsed, pskip = _parse_units(units)
    skipped.extend(pskip)
    rules = _parse_obj(params.get("rules"))
    wanted = set(rules) if isinstance(rules, list) else None
    all_rules = ("eval_exec", "shell_true", "unsafe_deserialize", "sql_string_build", "weak_crypto",
                 "dynamic_import", "unbounded_network", "broad_except_pass", "assert_validation", "hardcoded_path")
    active = [r for r in all_rules if wanted is None or r in wanted]
    findings = []
    for rel, tree, code in parsed:
        for node in ast.walk(tree):
            hit = None
            if isinstance(node, ast.Call):
                name = _call_name(node.func)
                arg = node.args[0] if node.args else None
                shell = any(k.arg == "shell" and _const(k.value) and k.value.value is True for k in node.keywords)
                has_timeout = any(k.arg == "timeout" for k in node.keywords)
                if "eval_exec" in active and name in ("eval", "exec", "compile") and arg and not _const(arg):
                    hit = ("eval_exec", "high", "eval/exec/compile with non-constant argument")
                elif "shell_true" in active and (name in ("os.system", "os.popen") or name.startswith("subprocess.")) and (shell or (arg and not isinstance(arg, (ast.List, ast.Tuple)))):
                    hit = ("shell_true", "high", "shell execution via shell=True or non-list command")
                elif "unsafe_deserialize" in active and name in ("pickle.load", "pickle.loads", "marshal.load", "marshal.loads", "yaml.load", "jsonpickle.decode") and not (name == "yaml.load" and any(k.arg in ("Loader", "loader") for k in node.keywords)):
                    hit = ("unsafe_deserialize", "high", "unsafe deserialization of untrusted data")
                elif "sql_string_build" in active and name.split(".")[-1] in ("execute", "executemany") and arg and (isinstance(arg, ast.JoinedStr) or (isinstance(arg, ast.BinOp) and isinstance(arg.op, (ast.Add, ast.Mod))) or (isinstance(arg, ast.Call) and _call_name(arg.func).endswith(".format"))):
                    hit = ("sql_string_build", "high", "SQL built by string formatting")
                elif "weak_crypto" in active and (name in ("hashlib.md5", "hashlib.sha1") or (name == "hashlib.new" and arg and _const(arg) and str(arg.value).lower() in ("md5", "sha1"))):
                    hit = ("weak_crypto", "medium", "weak hash (md5/sha1) for security-sensitive data")
                elif "dynamic_import" in active and name in ("__import__", "importlib.import_module") and arg and not _const(arg):
                    hit = ("dynamic_import", "medium", "dynamic import with non-constant module name")
                elif "unbounded_network" in active and name in ("requests.get", "requests.post", "requests.put", "requests.request", "requests.delete", "urlopen", "urllib.request.urlopen", "httpx.get", "httpx.post") and not has_timeout:
                    hit = ("unbounded_network", "medium", "network call without a timeout")
            elif isinstance(node, ast.ExceptHandler) and "broad_except_pass" in active:
                broad = node.type is None or (isinstance(node.type, ast.Name) and node.type.id in ("Exception", "BaseException")) or (isinstance(node.type, ast.Attribute) and node.type.attr in ("Exception", "BaseException"))
                body = node.body
                only_pass = len(body) == 1 and (isinstance(body[0], ast.Pass) or (isinstance(body[0], ast.Expr) and _const(body[0].value) and isinstance(body[0].value.value, str) and body[0].value.value.strip() == "..."))
                if broad and only_pass: hit = ("broad_except_pass", "medium", "broad except with pass/ellipsis body")
            elif isinstance(node, ast.Assert) and "assert_validation" in active:
                names = [n.id.lower() for n in ast.walk(node.test) if isinstance(n, ast.Name)]
                if any(any(u in nm for u in ("input", "request", "param", "user", "arg")) for nm in names):
                    hit = ("assert_validation", "medium", "assert used for user-input validation")
            elif isinstance(node, ast.Constant) and "hardcoded_path" in active and isinstance(node.value, str) and (node.value.startswith(("/home/", "/etc/")) or re.match(r"^[A-Za-z]:\\", node.value)):
                hit = ("hardcoded_path", "low", "absolute filesystem path literal")
            if hit:
                rule, sev, reason = hit
                ln = int(getattr(node, "lineno", 0) or 0)
                findings.append(_finding(severity=sev, rule=rule, file=rel, line=ln,
                                         symbol=_enclosing(tree, ln), message=_snippet(code, ln, mc), reason=_capstr(reason, mc)))
    return _finish("sast", findings, len(parsed), skipped, fail_on, floor, mf, mc, tr, {"rules_used": active})

# --------------------------------------------------------------------------- #
# secret
# --------------------------------------------------------------------------- #
def _clean_value(v): return str(v).strip().strip("'\"`,;")
def _is_placeholder(v): return bool(_RE_PLACEHOLDER.search(v))
def _redact(v):
    v = str(v); n = len(v)
    if n <= 6: return "*" * n
    if n <= 12: return v[:2] + "*" * (n - 4) + v[-2:]
    return v[:4] + "*" * 8 + v[-4:]
def _entropy(v):
    if not v: return 0.0
    counts = Counter(v); n = len(v)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())
def _secret_lines(params, cfg):
    text = params.get("text")
    label = "inline"
    if isinstance(text, str) and text.strip():
        capped, t, _ = truncate_text(text, max_chars=MAX_TEXT)
        return [(label, capped)], []
    pats = _str_list(params.get("paths"))
    if not pats:
        raw = str(params.get("path") or "").strip()
        if raw: pats = [raw]
    if not pats: raise ValueError("no input: pass text or path(s)")
    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    out, issues = [], []
    for fp in _collect_paths(pats, cfg, wd, issues):
        try:
            with open(fp, "rb") as fh: data = fh.read(MAX_BYTES + 1)
        except OSError: continue
        if b"\0" in data[:8192]: continue
        out.append((os.path.relpath(fp, wd), data[:MAX_BYTES].decode("utf-8", errors="replace")))
    if not out and not issues: raise ValueError("no readable input files")
    return out, issues
def run_secret(params, cfg, mfiles, mf, mc, floor, fail_on):
    min_entropy = _coerce_float(params.get("min_entropy"), 4.0, 0.0, 8.0)
    allow_ph = _as_bool(params.get("allow_placeholders"), True)
    lines, issues = _secret_lines(params, cfg)
    tr = bool(issues)
    findings, seen, scanned = [], set(), 0
    for label, text in lines:
        scanned += 1
        for lineno, line in enumerate(text.splitlines()[:MAX_LINES], 1):
            cands = []
            m = _RE_PEM.search(line)
            if m: cands.append(("private_key", m.group(0), "PEM private key header", "critical"))
            for rx, kind, reason, sev in ((_RE_AWS, "aws_key", "AWS access key id", "critical"), (_RE_SLACK, "slack_token", "Slack token", "critical"), (_RE_GITHUB, "github_token", "GitHub token", "critical"), (_RE_JWT, "jwt", "JSON Web Token", "critical")):
                for h in rx.finditer(line): cands.append((kind, h.group(0), reason, "critical"))
            for h in _RE_BEARER.finditer(line): cands.append(("bearer_token", h.group(1), "Bearer authorization token", "critical"))
            for h in _RE_ASSIGN.finditer(line):
                cands.append(("assignment", h.group(2), f"{h.group(1)} assignment", "high"))
            for h in _RE_QUOTED.finditer(line):
                v = _clean_value(h.group(1))
                if 12 <= len(v) <= 256 and _entropy(v) >= min_entropy:
                    cands.append(("entropy_candidate", v, "high Shannon entropy", "medium"))
            for kind, value, reason, sev in cands:
                value = _clean_value(value)
                if not value or (allow_ph and _is_placeholder(value)): continue
                if (lineno, value) in seen: continue
                seen.add((lineno, value))
                findings.append(_finding(severity=sev, rule=kind, file=label, line=lineno,
                                         symbol="", message=_capstr(reason, mc), reason=_capstr(reason, mc)))
    skipped = [{"path": str(i.get("path", "")), "reason": str(i.get("reason", ""))} for i in issues] if isinstance(issues, list) else []
    return _finish("secret", findings, scanned, skipped, fail_on, floor, mf, mc, tr,
                   {"redacted_top": _redact(_capstr(list(seen)[-1][1], 60)) if seen else ""})

# --------------------------------------------------------------------------- #
# complexity
# --------------------------------------------------------------------------- #
def _cyclomatic(node):
    score = 1
    for n in ast.walk(node):
        if isinstance(n, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.Assert)): score += 1
        elif isinstance(n, ast.BoolOp): score += len(n.values) - 1
        elif isinstance(n, ast.comprehension): score += len(n.ifs)
        elif isinstance(n, ast.Try): score += len(n.handlers)
        elif hasattr(ast, "Match") and isinstance(n, ast.Match): score += max(0, len(n.cases) - 1)
    return score
def _nesting(node):
    best = 0
    def visit(n, depth):
        nonlocal best
        for child in ast.iter_child_nodes(n):
            if isinstance(child, _NESTED): visit(child, depth + 1); best = max(best, depth + 1)
            else: visit(child, depth)
    visit(node, 0)
    return best
def _functions(tree, include_private):
    out = []
    def visit(node, classes):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef): visit(child, classes + [child.name])
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if include_private or not child.name.startswith("_"):
                    out.append((child, ".".join(classes + [child.name])))
                visit(child, classes)
            else: visit(child, classes)
    visit(tree, [])
    return out
def run_complexity(params, cfg, mfiles, mf, mc, floor, fail_on):
    units, skipped, tr = _load_units(params, cfg, mfiles)
    parsed, pskip = _parse_units(units)
    skipped.extend(pskip)
    th = _parse_obj(params.get("thresholds")) or {}
    high = _coerce_int(th.get("high", 11) if isinstance(th, dict) else 11, 11, 1, 100)
    medium = _coerce_int(th.get("medium", 6) if isinstance(th, dict) else 6, 6, 1, 100)
    medium = min(medium, high)
    inc = _as_bool(params.get("include_private"), False)
    findings, nfun = [], 0
    for rel, tree, code in parsed:
        for node, qual in _functions(tree, inc):
            nfun += 1
            cx = _cyclomatic(node); nest = _nesting(node)
            band = "high" if cx >= high else ("medium" if cx >= medium else "low")
            sev = {"high": "high", "medium": "medium", "low": "low"}[band]
            ln = int(getattr(node, "lineno", 0) or 0)
            findings.append(_finding(severity=sev, rule=f"complexity:{band}", file=rel, line=ln,
                                     symbol=_capstr(qual, mc), message=f"cyclomatic={cx} nesting={nest}",
                                     reason=f"cyclomatic={cx}, nesting {nest}, risk={band}"))
    return _finish("complexity", findings, len(parsed), skipped, fail_on, floor, mf, mc, tr,
                   {"functions": nfun, "thresholds_used": {"high": high, "medium": medium}})

# --------------------------------------------------------------------------- #
# clones
# --------------------------------------------------------------------------- #
def _tokenize(node):
    toks = []
    for n in ast.walk(node):
        if isinstance(n, ast.Name): toks.append(n.id.lower())
        elif isinstance(n, ast.Attribute): toks.append(n.attr.lower())
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)): toks.append(n.name.lower())
        elif isinstance(n, ast.arg): toks.append(n.arg.lower())
        elif isinstance(n, ast.keyword) and n.arg: toks.append(n.arg.lower())
        elif isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes, int, float, complex, bool)): toks.append("<lit>")
        elif isinstance(n, (ast.operator, ast.cmpop, ast.unaryop, ast.boolop)): toks.append(type(n).__name__.lower())
    return toks
# --- Issue #193: local stand-in for gate-owned apps._lib/similarity.py -------
# Apps may not import each other and gate solely owns apps/_lib/, so this block
# is replicated byte-for-byte in code_scan / diagnose / source_dedup until the
# helper lands (request filed in proposals/_lib-requests.md). Change all three
# together — do not let the scoring policies drift again.
def text_shingles(tokens, n=(2, 3)) -> Counter:
    """Multiset of contiguous token n-grams (2/3-grams by default)."""
    toks = list(tokens)
    out: Counter = Counter()
    for k in n:
        for i in range(len(toks) - k + 1):
            out[tuple(toks[i:i + k])] += 1
    return out
def dice_shared(a: Counter, b: Counter) -> tuple:
    """(score, shared_count); min/max denominator, clamped to [0, 1]."""
    keys = a.keys() | b.keys()
    numer = sum(min(a.get(k, 0), b.get(k, 0)) for k in keys)
    denom = sum(max(a.get(k, 0), b.get(k, 0)) for k in keys)
    return (max(0.0, min(1.0, numer / denom)) if denom else 0.0), numer
def dice(a: Counter, b: Counter) -> float:
    """Clamped multiset Dice with the single #193 policy: both-empty -> 0.0."""
    return dice_shared(a, b)[0]
def jaccard(a, b) -> float:
    """Set Jaccard with the same both-empty -> 0.0 policy."""
    union = a | b
    return len(a & b) / len(union) if union else 0.0
def run_clones(params, cfg, mfiles, mf, mc, floor, fail_on):
    units, skipped, tr = _load_units(params, cfg, mfiles)
    parsed, pskip = _parse_units(units)
    skipped.extend(pskip)
    th = _parse_obj(params.get("thresholds")) or {}
    rules = _parse_obj(params.get("rules")) or {}
    cfgm = th if isinstance(th, dict) and th else (rules if isinstance(rules, dict) else {})
    min_tok = _coerce_int(cfgm.get("min_tokens", 12), 12, 4, 100)
    threshold = _coerce_float(cfgm.get("threshold", 0.8), 0.8, 0.0, 1.0)
    exact = _coerce_float(cfgm.get("exact_threshold", 0.98), 0.98, 0.0, 1.0)
    units_list = []
    for rel, tree, code in parsed:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                toks = _tokenize(node)
                if len(toks) < min_tok:
                    skipped.append({"path": rel, "reason": f"short function {node.name} ({len(toks)}<{min_tok})"})
                else:
                    units_list.append((rel, node.name, int(getattr(node, "lineno", 0) or 0), toks))
    sh = [text_shingles(u[3]) for u in units_list]
    findings, cap = [], False
    for i in range(len(units_list)):
        for j in range(i + 1, len(units_list)):
            sim, shared = dice_shared(sh[i], sh[j])
            if sim < threshold: continue
            kind = "exact" if sim >= exact else "near"
            a, b = units_list[i], units_list[j]
            findings.append(_finding(severity=("high" if kind == "exact" else "medium"), rule=f"clone:{kind}",
                                     file=a[0], line=a[2], symbol=a[1],
                                     message=f"clone of {b[1]} ({kind}, similarity {sim:.2f}, {shared} shared)",
                                     reason=f"{b[0]}:{b[2]} {b[1]}"))
            if len(findings) >= HARD_MAX_FIND: cap = True; break
        if cap: break
    return _finish("clones", findings, len(parsed), skipped, fail_on, floor, mf, mc, tr or cap,
                   {"units": len(units_list), "threshold": threshold})

# --------------------------------------------------------------------------- #
# dead symbols
# --------------------------------------------------------------------------- #
def _decorator_name(node):
    if isinstance(node, ast.Name): return node.id
    if isinstance(node, ast.Attribute): return node.attr
    if isinstance(node, ast.Call): return _decorator_name(node.func)
    return ""
def _base_names(node):
    out = set()
    for b in getattr(node, "bases", []):
        out.add(b.id if isinstance(b, ast.Name) else (b.attr if isinstance(b, ast.Attribute) else ""))
    return out
def run_dead(params, cfg, mfiles, mf, mc, floor, fail_on):
    units, skipped, tr = _load_units(params, cfg, mfiles)
    parsed, pskip = _parse_units(units)
    skipped.extend(pskip)
    rules = _parse_obj(params.get("rules")) or {}
    entry = set(_str_list(rules.get("entry_names", "main,execute,generate_interface,setup,teardown")) if isinstance(rules, dict) else [])
    string_refs = _as_bool(rules.get("string_refs", True), True) if isinstance(rules, dict) else True
    defs, all_names, decs, refs = [], set(), set(), Counter()
    for rel, tree, code in parsed:
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets) and isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                for elt in node.value.elts:
                    if _const(elt) and isinstance(elt.value, str): all_names.add(elt.value)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                for d in getattr(node, "decorator_list", []):
                    nm = _decorator_name(d)
                    if nm: decs.add(nm)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load): refs[node.id] += 1
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load): refs[node.attr] += 1
            elif string_refs and _const(node) and isinstance(node.value, str) and re.match(r"^[A-Za-z_]\w*$", node.value): refs[node.value] += 1
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defs.append((rel, node.name, node.name, "function", False, int(getattr(node, "lineno", 0) or 0)))
            elif isinstance(node, ast.ClassDef):
                is_handler = "AppHandler" in _base_names(node)
                defs.append((rel, node.name, node.name, "class", is_handler, int(getattr(node, "lineno", 0) or 0)))
                for m in node.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        defs.append((rel, m.name, f"{node.name}.{m.name}", "method", is_handler and m.name in _MODES, int(getattr(m, "lineno", 0) or 0)))
    findings, kept = [], []
    for rel, simple, qual, kind, hook, ln in defs:
        reason = ""
        if simple.startswith("__") and simple.endswith("__"): reason = "dunder"
        elif simple in entry: reason = "entry name"
        elif simple.startswith("test_"): reason = "test_*"
        elif simple in decs: reason = "decorator"
        elif simple in all_names: reason = "__all__"
        elif hook: reason = "AppHandler hook"
        elif refs.get(simple, 0) or refs.get(qual.split(".")[-1], 0): reason = "referenced"
        if reason: kept.append({"name": _capstr(qual, mc), "reason": reason}); continue
        sev = "medium" if simple.startswith("_") else "high"
        findings.append(_finding(severity=sev, rule=f"dead:{kind}", file=rel, line=ln,
                                 symbol=_capstr(qual, mc), message=f"unreferenced {kind} {simple}",
                                 reason=f"zero whole-tree references; risk={'private' if sev == 'medium' else 'public'}"))
    return _finish("dead", findings, len(parsed), skipped, fail_on, floor, mf, mc, tr,
                   {"definitions": len(defs), "kept": kept[:40]})

# --------------------------------------------------------------------------- #
# imports
# --------------------------------------------------------------------------- #
def _under_prefix(module, prefixes): return any(module == p or module.startswith(p + ".") for p in prefixes)
def _find_cycles(adj, nodes, max_cycles, mc):
    color = {n: 0 for n in nodes}; cycles, seen = [], set()
    for start in sorted(nodes):
        if color.get(start, 0) != 0: continue
        color[start] = 1; path = [start]; stack = [(start, iter(sorted(adj.get(start, ()))))]
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None: color[node] = 2; stack.pop(); path.pop(); continue
            if nxt not in color: continue
            c = color[nxt]
            if c == 1:
                idx = path.index(nxt) if nxt in path else 0
                cyc = path[idx:] + [nxt]; key = tuple(sorted(set(cyc)))
                if key not in seen:
                    seen.add(key); members = cyc[:-1]
                    cycles.append({"modules": members, "edge_count": len(members),
                                   "reason": _capstr(" -> ".join(cyc), mc)})
                    if len(cycles) >= max_cycles: return cycles, True
            elif c == 0:
                color[nxt] = 1; path.append(nxt); stack.append((nxt, iter(sorted(adj.get(nxt, ())))))
    return cycles, False
def run_imports(params, cfg, mfiles, mf, mc, floor, fail_on):
    units, skipped, tr = _load_units(params, cfg, mfiles)
    parsed, pskip = _parse_units(units)
    skipped.extend(pskip)
    rules = _parse_obj(params.get("rules")) or {}
    app_roots = _str_list(rules.get("app_roots", "apps")) if isinstance(rules, dict) else ["apps"]
    allow = _str_list(rules.get("allow", "core.app.app_manager,apps._lib")) if isinstance(rules, dict) else ["core.app.app_manager", "apps._lib"]
    findings, adj, nodes, imports = [], {}, set(), 0
    reasons = {"app_to_app": "app imports another app; breaks the single-writer model",
               "core_to_apps": "core must not depend on apps",
               "apps_core_internal": "apps may import only core.app.app_manager, not core internals"}
    for rel, tree, code in parsed:
        module = rel[:-3].replace(os.sep, ".") if rel.endswith(".py") else rel.replace(os.sep, ".")
        module = module.rstrip(".")
        nodes.add(module); adj.setdefault(module, set())
        for node in ast.walk(tree):
            target = None
            if isinstance(node, ast.Import):
                for a in node.names: target = a.name; break
            elif isinstance(node, ast.ImportFrom) and node.module:
                target = node.module
            if not target: continue
            imports += 1
            if _under_prefix(target, allow) or target.split(".")[0] in STDLIB: continue
            if _under_prefix(module, app_roots) and _under_prefix(target, app_roots): rule = "app_to_app"
            elif _under_prefix(module, ["core"]) and _under_prefix(target, app_roots): rule = "core_to_apps"
            elif _under_prefix(module, app_roots) and _under_prefix(target, ["core"]): rule = "apps_core_internal"
            else: rule = None
            if rule:
                adj[module].add(target); nodes.add(target); adj.setdefault(target, set())
                findings.append(_finding(severity="high", rule=rule, file=rel,
                                         line=int(getattr(node, "lineno", 0) or 0), symbol=target,
                                         message=f"forbidden import {target}", reason=reasons[rule]))
    cycles, ctr = _find_cycles(adj, nodes, 12, mc)
    for c in cycles:
        findings.append(_finding(severity="medium", rule="cycle", file="", line=0,
                                 symbol=c["modules"][0] if c["modules"] else "",
                                 message=c["reason"], reason="import cycle within scanned set"))
    return _finish("imports", findings, len(parsed), skipped, fail_on, floor, mf, mc, tr or ctr,
                   {"import_count": imports, "cycles": cycles})

# --------------------------------------------------------------------------- #
# deps (offline advisory hygiene — never fabricates a CVE)
# --------------------------------------------------------------------------- #
def _norm_name(n): return re.sub(r"[-_.]+", "-", str(n)).strip().lower()
def _parse_requirements(text, max_deps):
    out = []
    for raw in text.splitlines()[:MAX_LINES]:
        line = raw.strip()
        if not line or line.startswith(("#", "-r", "-c", "-e", "-f", "-i", "--")): continue
        line = re.split(r"\s+#", line, 1)[0].strip().strip("'\"")
        spec = line.split(";", 1)[0].strip()
        if _RE_DIRECT.match(spec):
            egg = re.search(r"[#&]egg=([A-Za-z0-9._-]+)", spec)
            name = egg.group(1) if egg else re.sub(r"\.git$", "", re.split(r"[?#]", spec)[0].rstrip("/").split("/")[-1], flags=re.I) or "direct-ref"
            out.append({"name": name, "version": spec, "license": ""})
        else:
            m = _RE_DEP_LINE.match(spec)
            if not m: continue
            ver = m.group(2).strip()
            if ver.startswith("@"): ver = ver[1:].strip()
            out.append({"name": m.group(1), "version": ver, "license": ""})
        if len(out) >= max_deps: break
    return out
def run_deps(params, cfg, mfiles, mf, mc, floor, fail_on):
    rules = _parse_obj(params.get("rules")) or {}
    cfgm = rules if isinstance(rules, dict) else {}
    deps = [d for d in _parse_list(cfgm.get("deps")) if isinstance(d, dict)]
    for d in _parse_list(params.get("sources_json")):
        if isinstance(d, dict) and d.get("name"): deps.append(d)
    if params.get("text"):
        deps.extend(_parse_requirements(str(params["text"]), HARD_MAX_FIND))
    if not deps:
        return _fail("no dependencies supplied (pass text, sources_json or rules.deps)", "deps")
    policy = cfgm.get("policy") if isinstance(cfgm.get("policy"), dict) else {}
    advisory = cfgm.get("advisory") if isinstance(cfgm.get("advisory"), dict) else {}
    require_pin = _as_bool(policy.get("require_pinned"), False)
    ban_direct = _as_bool(policy.get("ban_direct_refs"), False)
    allow = {str(x).lower() for x in (policy.get("licenses_allow") or [])}
    deny = {str(x).lower() for x in (policy.get("licenses_deny") or [])}
    risky = {_norm_name(x) for x in (advisory.get("risky_names") or [])}
    risky_pre = tuple(_norm_name(x) for x in (advisory.get("risky_prefixes") or []))
    notes = advisory.get("notes") if isinstance(advisory.get("notes"), dict) else {}
    findings, by_name = [], {}
    for d in deps:
        name = _capstr(d.get("name", ""), mc); ver = _capstr(d.get("version", ""), mc)
        lic = str(d.get("license", "")).strip()
        by_name.setdefault(_norm_name(name), []).append(ver)
        if _RE_DIRECT.match(ver) or ver.lower().endswith(".git"):
            sev, issue = ("high" if ban_direct else "medium"), "direct_ref"
            reason = "direct VCS/URL/file reference - not reproducible"
        elif not ver or ver in ("*", "latest", "x", "X", "*.*") or _RE_NO_UPPER.match(ver):
            sev, issue = ("high" if require_pin else "medium"), "unpinned"
            reason = "no version pinned" if not ver else f"version '{ver}' has no upper bound / is a wildcard"
        elif _RE_PRERELEASE.search(ver):
            sev, issue, reason = "low", "prerelease", "prerelease pin - unstable for production"
        else:
            sev = issue = reason = ""
        if issue:
            findings.append(_finding(severity=sev, rule=issue, file="", line=0, symbol=name,
                                     version=ver, message=f"{name} {ver}: {reason}", reason=reason))
        if _norm_name(name) in risky or (risky_pre and _norm_name(name).startswith(risky_pre)):
            note = notes.get(name, "name matches caller advisory list")
            findings.append(_finding(severity="high", rule="risky_name", file="", line=0, symbol=name,
                                     message=f"{name}: {note}", reason=note + " (advisory - verify)"))
        else:
            sub = _norm_name(name).translate(_CONFUSABLES)
            if sub != _norm_name(name) and sub in _POPULAR:
                findings.append(_finding(severity="high", rule="risky_name", file="", line=0, symbol=name,
                                         message=f"{name} resembles '{sub}' - verify spelling",
                                         reason="confusable-name typo heuristic (advisory - verify)"))
        low = lic.lower()
        if low and low in deny:
            findings.append(_finding(severity="high", rule="license_denied", file="", line=0, symbol=name,
                                     message=f"license '{lic}' is deny-listed", reason="deny-listed license"))
        elif allow and not low:
            findings.append(_finding(severity="medium", rule="license_missing", file="", line=0, symbol=name,
                                     message="license not declared while allow-list configured", reason="license not declared"))
        elif allow and low not in allow:
            findings.append(_finding(severity="high", rule="license_not_allowed", file="", line=0, symbol=name,
                                     message=f"license '{lic}' not in allow-list", reason="license not in allow-list"))
    for norm, vers in by_name.items():
        distinct = sorted(set(v for v in vers if v))
        if len(distinct) > 1:
            findings.append(_finding(severity="medium", rule="duplicate_version", file="", line=0, symbol=norm,
                                     message=f"{norm} resolves to conflicting versions {', '.join(distinct)}",
                                     reason="duplicate/aliased names with conflicting versions"))
    res = _finish("deps", findings, 0, [], fail_on, floor, mf, mc, False)
    if res["findings"]:
        top = res["findings"][0]
        res["verify_hint"] = _verify(top.get("symbol", ""), top.get("version", ""), mc)
    return res

# --------------------------------------------------------------------------- #
# dispatch / interface / handler
# --------------------------------------------------------------------------- #
_MODES_FN = {"lint": run_lint, "sast": run_sast, "secret": run_secret, "complexity": run_complexity,
             "clones": run_clones, "dead": run_dead, "imports": run_imports, "deps": run_deps}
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
    if mode: request_lines.append(f"  Mode: {mode}")
    if params.get("path") or (result or {}).get("path"):
        request_lines.append(f"  Path: {params.get('path') or (result or {}).get('path')}")
    elif params.get("text"):
        request_lines.append(f"  Input: text ({len(str(params['text']))} chars)")
    rendered = build_interface(_APP_ID, tab_label, request_lines, result, _render, EMPTY_HINT)
    out, _tr, _l, _c = truncate_lines(rendered, max_lines=50)
    return out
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
        if result.get("past_action_summary"): return result["past_action_summary"]
        if not result.get("success"): return f"code_scan failed: {result.get('error', 'unknown error')}"
        return _summary(result.get("mode", ""), findings=result.get("finding_count", 0), clean=str(result.get("clean")).lower())
