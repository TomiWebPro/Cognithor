"""code_gate - read-only pre/post-commit + fix-loop gate (SPLIT B survivor).

Folds assertion_audit / error_path_audit / diff_review / scope_guard /
prompt_injection_scan + queued finding_triage into ONE app (mode param:
asserts|errors|diff|scope|ingest|triage|sweep). One diff-parse front end, one
fixed severity normalizer (critical/high/medium/low + alias table), one triage
ranker (dedupe file|symbol|message slug, priority = weight x effort, fixed
handler_hint table). Tab-state echo; stdlib only; no execution/writes/network;
paths path-guarded.
"""
from __future__ import annotations
import ast, fnmatch, glob, json, os, re
from typing import Optional
from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import (PathAccessError, path_error_result, resolve_fs_path,
                                  service_path_error)
from core.app.app_manager import AppHandler
_APP_ID = "code_gate"
_MODES = ("asserts", "errors", "diff", "scope", "ingest", "triage", "sweep")
_OPS = ("run", "list", "clear")
_SEVERITIES = ("critical", "high", "medium", "low")
_SEV_RANK = {"critical": 3, "high": 2, "medium": 1, "low": 0}
_SEV_WEIGHT = {"critical": 16, "high": 8, "medium": 4, "low": 1}
_EFFORT_FACTOR = {"small": 1.0, "medium": 0.7, "large": 0.4}
_ZERO = {s: 0 for s in _SEVERITIES}
# Fixed severity alias table: unknown -> medium with a reason, never critical.
_SEV_ALIASES = {"critical": "critical", "blocker": "critical", "leak": "critical", "secret": "critical", "severe": "critical", "high": "high", "error": "high", "fatal": "high", "medium": "medium", "warning": "medium", "warn": "medium", "moderate": "medium", "low": "low", "info": "low", "note": "low", "minor": "low"}
DEF_MAX_FIND = 60; HARD_MAX_FIND = 200
DEF_MAX_CHARS = 240; HARD_MAX_CHARS = 1000
DEF_MAX_FIX = 5; HARD_MAX_FIX = 20
DEF_MAX_FILES = 60; HARD_MAX_FILES = 200
DEF_MAX_TESTS = 80; HARD_MAX_TESTS = 200
MAX_TEXT = 40_000; MAX_BYTES = 512 * 1024; MAX_LINES = 5000
MAX_SRC = 8000; MAX_OUT = 4000; MAX_OUT_PATHS = 12; SNIP = 40; MAX_LINES_ING = 400
EXCLUDE = {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".tox", "dist", "build"}
_MAGIC = ("*", "?", "[")
PLACEHOLDER = ("TODO: expected", "TODO: arrange")
SUFFIXES = ("_none_empty", "_boundary", "_happy", "_raises")
EMPTY_HINT = ('Not executed yet. Run execute with {"mode":"asserts","text":"def test_x():' '\\n    pass"} or {"mode":"diff","text":"<unified diff>"} or ' '{"mode":"triage","findings_json":"[{...}]"}.')
def _coerce_int(v, d, lo, hi):
    try: n = int(v)
    except (TypeError, ValueError): n = d
    return max(lo, min(hi, n))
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
    out, tr, _ = truncate_text(" ".join(str(v).split()), max_chars=max_chars, marker="")
    return out, bool(tr)
def _capstr(v, max_chars=200): return _cap(v, max_chars)[0]
from apps._lib.params import str_list as _str_list
from apps._lib.results import failure_result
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
def _fail(error, mode=""):
    return failure_result("code_gate", error,
                          defaults={"mode": mode, "clean": False, "ready": False, "findings": [], "finding_count": 0, "severity_counts": dict(_ZERO), "backlog": [], "top": [], "focus_hint": "", "scaffold_params": "", "impact_params": "", "clean_text": ""},
                          summary=f"code_gate failed: {error}")
def _cleared(mode):
    r = _fail("", mode); r.update({"success": True, "op": "clear", "clean": True, "ready": True, "past_action_summary": f"code_gate: cleared ({mode})"})
    return r
def _counts(findings):
    c = dict(_ZERO)
    for f in findings:
        s = f.get("severity", "low")
        if s in c: c[s] += 1
    return c
from apps._lib.scan import at_floor as _at_floor_shared, finding as _finding, norm_severity as _norm_severity_shared, scan_summary as _scan_summary
def _summary(mode, **kv):
    return _scan_summary("code_gate", mode, **kv)
def _norm_severity(raw):
    return _norm_severity_shared(raw, aliases=_SEV_ALIASES)
def _at_floor(sev, floor): return _at_floor_shared(sev, floor, unknown_rank=1)
def _read_direct(params, cfg):
    """Inline text or path-guarded file -> (text, kind, truncated); raises."""
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, tr, _ = truncate_text(text, max_chars=MAX_TEXT)
        return capped, "text", tr
    raw_path = str(params.get("path") or "").strip()
    if not raw_path: raise ValueError("no input: pass text or a path-guarded path")
    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    cand = raw_path if os.path.isabs(raw_path) else os.path.join(wd, raw_path)
    resolved = resolve_fs_path(cand, app_config=cfg, expect="file", must_exist=True)
    # Issue #524: deny service-owned/credential paths before any byte read.
    _denied = service_path_error(resolved)
    if _denied:
        raise PathAccessError(_denied)
    with open(resolved, "rb") as fh: data = fh.read(MAX_BYTES + 1)
    ftr = len(data) > MAX_BYTES
    if b"\0" in data[:8192]: raise ValueError("file appears to be binary (NUL byte found)")
    content = data[:MAX_BYTES].decode("utf-8", errors="replace").replace("\0", "")
    capped, ttr, _ = truncate_text(content, max_chars=MAX_TEXT)
    return capped, "path", (ftr or ttr)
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
def _collect_py(patterns, cfg, base):
    files, seen, issues = [], set(), []
    def add(fp, pat=None):
        fp = os.path.normpath(fp)
        if not os.path.isfile(fp):
            return
        # Issue #177: re-validate every discovered file against the jail; the
        # non-glob anchor check alone lets `..` in a glob result escape it.
        try:
            resolve_fs_path(fp, app_config=cfg, default=base, must_exist=True, expect="file")
        except Exception as e:
            issues.append({"file": pat or fp, "reason": _capstr(f"Path outside allowed roots: {e}", 200)})
            return
        # Issue #524: deny service-owned/credential paths for collected files.
        _denied = service_path_error(os.path.realpath(fp))
        if _denied:
            issues.append({"file": pat or fp, "reason": _capstr(_denied, 200)})
            return
        if fp not in seen: seen.add(fp); files.append(fp)
    for pat in patterns:
        cand = pat if os.path.isabs(pat) else os.path.join(base, pat)
        if _has_magic(cand):
            anchor, rel = _glob_anchor(cand)
            try: root = resolve_fs_path(anchor, app_config=cfg, default=base, must_exist=True, expect="dir")
            except Exception as e: issues.append({"file": pat, "reason": _capstr(str(e), 200)}); continue
            if ".." in [p for p in rel.replace("\\", "/").split("/") if p]:
                issues.append({"file": pat, "reason": "glob pattern contains a parent-directory ('..') segment"})
                continue
            try:
                for fp in sorted(glob.glob(os.path.join(root, rel), recursive=True), key=str.lower): add(fp, pat)
            except Exception as e: issues.append({"file": pat, "reason": _capstr(str(e), 200)})
        else:
            try: resolved = resolve_fs_path(cand, app_config=cfg, default=base, must_exist=False)
            except Exception as e: issues.append({"file": pat, "reason": _capstr(str(e), 200)}); continue
            if os.path.isdir(resolved):
                for dp, dns, fns in os.walk(resolved, topdown=True, followlinks=False):
                    dns[:] = sorted(d for d in dns if d not in EXCLUDE)
                    for n in sorted(fns, key=str.lower):
                        if n.endswith(".py"): add(os.path.join(dp, n))
            elif os.path.isfile(resolved): add(resolved)
            else: issues.append({"file": pat, "reason": "path not found"})
    return files, issues
def _read_file(fp, cap=MAX_BYTES):
    # Issue #524: deny service-owned/credential paths before any byte read.
    _denied = service_path_error(os.path.realpath(fp))
    if _denied:
        return None, _denied
    try:
        if os.path.getsize(fp) > cap: return None, "oversized file skipped"
        with open(fp, "rb") as fh: data = fh.read(cap + 1)
    except OSError as e: return None, f"unreadable: {type(e).__name__}"
    if len(data) > cap: return None, "oversized file skipped"
    if b"\0" in data[:8192]: return None, "binary file skipped"
    return data.decode("utf-8", errors="replace"), ""
D_GIT = re.compile(r"^diff --git\s+a/(?P<a>.+?)\s+b/(?P<b>.+?)\s*$")
D_PLUS = re.compile(r"^\+\+\+\s+(?P<file>b/)?(?P<path>.+?)\s*$")
D_HUNK = re.compile(r"^@@\s+-(?P<old>\d+)(?:,\d+)?\s+\+(?P<new>\d+)(?:,\d+)?\s+@@")
D_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(?P<n>[A-Za-z_]\w*)\s*\((?P<p>.*)\)\s*(?:->.*)?:\s*$")
D_CLS = re.compile(r"^\s*class\s+(?P<n>[A-Za-z_]\w*)\s*(?:\((?P<p>.*)\))?\s*:\s*$")
D_TEST = re.compile(r"(^|/)(tests?|spec|specs)(/|$)")  # test-path hint
D_TESTN = re.compile(r"(^|/)(test_[^/]+|[^/]+_test)\.py$")
DIFF_RULES = {"dangerous_call": ("high", "eval/exec/shell call in added code"), "validation_removed": ("high", "assert/raise/guard removed"), "signature_change": ("high", "public signature changed without a test"), "debug": ("medium", "debug print/logging in added code"), "bare_except": ("medium", "bare except catches everything"), "swallow": ("medium", "exception swallowed without handling"), "todo": ("low", "new TODO/FIXME marker"), "commented_code": ("low", "commented-out code left behind")}
R_DANG = re.compile(r"\beval\s*\(|\bexec\s*\(|\bos\.system\s*\(|\bsubprocess\.\w*shell\s*=\s*True|\bPopen\s*\([^\n]*shell\s*=\s*True")
R_DEBG = re.compile(r"\bprint\s*\(|\blogging\.\w*debug\s*\(|\bconsole\.log\s*\(")
R_BARE = re.compile(r"^\s*except\s*:\s*$")
R_SWH = re.compile(r"^\s*except\b.*:\s*$")
R_SWB = re.compile(r"^\s*(pass|\.\.\.)\s*(#.*)?$")
R_TODO = re.compile(r"TODO|FIXME|XXX|HACK")
R_COM = re.compile(r"^\s*#\s*(def\s+|class\s+|import\s+|from\s+|[A-Za-z_]\w*\s*=[^=])")
R_VAL = re.compile(r"\bassert\b|\braise\b|\bif\s+not\b")
def parse_diff(source, max_lines=MAX_LINES):
    from apps._lib.diff import iter_diff_events  # shared boundary contract (issue #491)
    all_lines = source.splitlines()
    out = {"lines_trunc": len(all_lines) > max_lines, "paths": [], "test_touched": False, "added": [], "removed": [], "added_defs": {}, "removed_defs": {}}
    seen, cur, nw, ol = set(), "", 0, 0
    def note(p):
        nonlocal out
        p = p.strip().replace("\\", "/")
        while p.startswith("./"): p = p[2:]
        p = re.sub(r"/{2,}", "/", p)
        if p and p != "/dev/null" and p not in seen:
            seen.add(p); out["paths"].append(p)
            if D_TEST.search(p) or D_TESTN.search(p): out["test_touched"] = True
        return p
    def sig(line):
        m = D_DEF.match(line)
        if m: return m.group("n"), re.sub(r"\s+", "", m.group("p"))
        m = D_CLS.match(line)
        if m: return m.group("n"), re.sub(r"\s+", "", m.group("p") or "")
        return None
    for kind, payload in iter_diff_events(source, max_lines=max_lines):
        if kind == "git":
            m = D_GIT.match(payload)
            if m: cur = note(m.group("b"))
        elif kind == "plus":
            # Only reachable outside hunks: the shared iterator keeps hunk-body
            # '+++ ' lines as added text, closing the phantom-file hole.
            m = D_PLUS.match(payload)
            if m: cur = note(m.group("path"))
        elif kind == "minus":
            # Legacy replay: '--- ' headers fall into the removed-line path.
            raw = payload
            c = raw[1:]; s = sig(c)
            if s: out["removed_defs"][s[0]] = (ol, s[1], cur)
            if cur and R_VAL.search(c): out["removed"].append((cur, max(1, nw), c))
            ol += 1
        elif kind == "hunk":
            m = D_HUNK.match(payload)
            if m: nw = int(m.group("new")); ol = int(m.group("old"))
        elif kind == "line":
            sub, c = payload
            if sub == "add":
                s = sig(c)
                if s: out["added_defs"][s[0]] = (nw, s[1], cur)
                if cur: out["added"].append((cur, nw, c))
                nw += 1
            elif sub == "del":
                s = sig(c)
                if s: out["removed_defs"][s[0]] = (ol, s[1], cur)
                if cur and R_VAL.search(c): out["removed"].append((cur, max(1, nw), c))
                ol += 1
            elif c:
                nw += 1; ol += 1
    return out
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


def _focus_hint(top, max_chars):
    if not top: return ""
    file = top.get("file") or ""
    needle = " ".join(str(top.get("message", "")).split())[:40] or top.get("rule", "")
    cmds = [("read_from_file", {"filePath": file})]
    if file:
        cmds.append(("code_grep", {"query": needle, "file_glob": os.path.basename(file), "context_lines": 2}))
    return _command_hint(*cmds, max_chars=max_chars)
def _read_params(finding, max_chars):
    if not finding or not finding.get("file"): return ""
    return _capstr(json.dumps({"filePath": finding["file"], "line": int(finding.get("line") or 1)}, ensure_ascii=False), max_chars)
def scan_diff(parsed, fail_on, max_findings, max_chars):
    fail_set = {"high"} if fail_on is None else set(_str_list(fail_on))
    findings, swallow = [], None
    def add(path, line, rule, snippet="", severity=None, reason=None):
        sev = severity or DIFF_RULES[rule][0]; why = reason or DIFF_RULES[rule][1]
        findings.append(_finding(severity=sev, rule=rule, file=_capstr(path, max_chars), line=int(line), message=_capstr(why, max_chars), reason=_capstr(why, max_chars), snippet=_capstr(snippet, max_chars)))
    for path, line, content in parsed["added"]:
        if swallow is not None:
            if R_SWB.match(content): add(swallow[0], swallow[1], "swallow", snippet=swallow[2])
            swallow = None
        st = content.strip()
        if not st: continue
        if R_DANG.search(content): add(path, line, "dangerous_call", content)
        if R_DEBG.search(content) and not st.startswith("#"): add(path, line, "debug", content)
        if R_BARE.match(content): add(path, line, "bare_except", content)
        if R_TODO.search(content): add(path, line, "todo", content)
        if R_COM.match(content): add(path, line, "commented_code", content)
        if R_SWH.match(content): swallow = (path, line, content)
    for path, line, content in parsed["removed"]:
        add(path, line, "validation_removed", content)
    for name, (ln, np_, dp) in parsed["added_defs"].items():
        if name in parsed["removed_defs"]:
            op_ = parsed["removed_defs"][name][1]
            if op_ != np_:
                sev = "medium" if parsed["test_touched"] else "high"
                add(dp, ln, "signature_change", f"{name}({np_})", severity=sev, reason=("public signature changed (a test file is in this diff)" if parsed["test_touched"] else "public signature changed with no test file in this diff"))
    findings.sort(key=lambda f: (-_SEV_RANK.get(f["severity"], 1), f["file"], f["line"], f["rule"]))
    total = len(findings); emitted = findings[:max_findings]
    truncated = bool(parsed["lines_trunc"] or total > max_findings)
    ready = not any(f["severity"] in fail_set or f["rule"] in fail_set for f in emitted)
    return {"success": True, "mode": "diff", "clean": total == 0, "ready": ready, "findings": emitted, "finding_count": total, "severity_counts": _counts(emitted), "files": parsed["paths"][:HARD_MAX_FILES], "test_touched": parsed["test_touched"], "focus_hint": _focus_hint(emitted[0], max_chars) if emitted else "", "truncated": truncated, "past_action_summary": _summary( "diff", findings=total, ready=str(ready).lower(), files=len(parsed["paths"]), truncated=str(truncated).lower())}
DEFAULT_DENY = ["*.pyc", "__pycache__/*", "*.tmp", "*.log", ".env*", "*.key", "*.pem"]
R_ABS = re.compile(r"^[A-Za-z]:[\\/]")
def _traversal(p): return p.startswith("/") or bool(R_ABS.match(p)) or ".." in p.split("/")
def _match_glob(p, globs):
    base = p.rsplit("/", 1)[-1]
    for g in globs:
        try:
            if fnmatch.fnmatchcase(p, g) or fnmatch.fnmatchcase(base, g): return g
        except Exception: continue
    return ""
def scan_scope(parsed, rules, max_findings, max_chars):
    allow = _str_list(rules.get("allow") or [])
    deny = _str_list(rules.get("deny")) or list(DEFAULT_DENY)
    findings, out_paths = [], []
    for p in parsed["paths"][:HARD_MAX_FILES]:
        if _traversal(p):
            decision, rule, reason, sev = "out", "traversal", "absolute path or '..' traversal segment", "critical"
        else:
            g = _match_glob(p, deny)
            if g: decision, rule, reason, sev = "out", "deny", f"matches deny glob '{g}'", "high"
            elif allow and not _match_glob(p, allow):
                decision, rule, reason, sev = "out", "implicit-deny", "not matched by any allow glob", "medium"
            elif allow:
                decision, rule, reason, sev = "in", "allow", f"matches allow glob '{_match_glob(p, allow)}'", "low"
            else:
                decision, rule, reason, sev = "in", "default-allow", "no allow globs configured (allow all not denied)", "low"
        if decision == "in": continue
        findings.append(_finding(severity=sev, rule=rule, file=_capstr(p, max_chars), message=_capstr(reason, max_chars), reason=_capstr(reason, max_chars), decision=decision))
        if len(out_paths) < MAX_OUT_PATHS: out_paths.append(p)
    findings.sort(key=lambda f: (-_SEV_RANK.get(f["severity"], 1), f["file"]))
    total = len(findings); emitted = findings[:max_findings]
    out_scope = sum(1 for f in emitted if f.get("decision") == "out")
    clean = out_scope == 0
    truncated = bool(parsed["lines_trunc"] or total > max_findings)
    return {"success": True, "mode": "scope", "clean": clean, "ready": clean, "findings": emitted, "finding_count": total, "severity_counts": _counts(emitted), "changed_count": len(parsed["paths"]), "out_paths": out_paths, "allow_globs": allow, "deny_globs": deny, "focus_hint": _focus_hint(out_paths[0] and {"file": out_paths[0], "message": ""}, max_chars) if out_paths else "", "truncated": truncated, "past_action_summary": _summary( "scope", clean=str(clean).lower(), files=len(parsed["paths"]), out=out_scope, truncated=str(truncated).lower())}
DOTTED = {"placeholder": ("high", "unfilled TODO: expected/TODO: arrange placeholder"), "no_assert": ("high", "no assertion in test body"), "trivial": ("medium", "trivial assertion"), "broad_raises": ("medium", "broad Exception/BaseException raises")}
VPRI = {"placeholder": 5, "no_assert": 4, "trivial": 3, "broad_raises": 2, "ok": 1}
def _dot(node):
    if isinstance(node, ast.Name): return node.id
    if isinstance(node, ast.Attribute):
        b = _dot(node.value); return f"{b}.{node.attr}" if b else node.attr
    return ""
def _assertions(root):
    found = {}
    class C(ast.NodeVisitor):
        def visit_FunctionDef(self, node):
            if node is not root and node.name.startswith("test"): return
            self.generic_visit(node)
        visit_AsyncFunctionDef = visit_FunctionDef
        def visit_Assert(self, node):
            found[id(node)] = ("assert", node); self.generic_visit(node)
        def visit_Call(self, node):
            f = node.func; name = dotted = ""
            if isinstance(f, ast.Attribute): name, dotted = f.attr, _dot(f)
            elif isinstance(f, ast.Name): name = dotted = f.id
            if name.startswith("assert"): found[id(node)] = ("assert_call", node)
            if name in ("raises", "assertRaises") and (name == "assertRaises" or "pytest" in dotted):
                found[id(node)] = ("raises", node)
            self.generic_visit(node)
    C().visit(root)
    return list(found.values())
def _trivial(kind, node):
    if kind == "assert":
        t = node.test
        if isinstance(t, ast.Constant) and t.value is not None: return f"assert {t.value!r}"
        if isinstance(t, ast.Compare) and len(t.ops) == 1 and len(t.comparators) == 1 and \
                ast.dump(t.left, include_attributes=False) == ast.dump(t.comparators[0], include_attributes=False):
            return "self-comparison (x == x)"
    if kind == "assert_call":
        f = node.func; name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        a = node.args
        if name in ("assertTrue", "assertFalse") and len(a) == 1 and isinstance(a[0], ast.Constant):
            return f"{name}({a[0].value!r})"
        if name == "assertEqual" and len(a) >= 2 and \
                ast.dump(a[0], include_attributes=False) == ast.dump(a[1], include_attributes=False):
            return "assertEqual with identical operands"
    return ""
def _broad(kind, node):
    if kind != "raises" or not node.args: return False
    e = node.args[0]
    if isinstance(e, ast.Name): return e.id in ("Exception", "BaseException")
    if isinstance(e, ast.Attribute): return e.attr in ("Exception", "BaseException")
    return False
def _tests(tree, include_unittest):
    found = []
    class F(ast.NodeVisitor):
        def __init__(self): self.stack = []
        def visit_ClassDef(self, node):
            self.stack.append(node); self.generic_visit(node); self.stack.pop()
        def visit_FunctionDef(self, node):
            if node.name.startswith("test") and (include_unittest or not self.stack): found.append(node)
            self.generic_visit(node)
        visit_AsyncFunctionDef = visit_FunctionDef
    F().visit(tree)
    found.sort(key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)))
    return found
def scan_asserts(units, include_unittest, max_tests, max_chars):
    findings, truncated = [], False
    for unit in units:
        source, path = unit["source"], unit.get("path") or ""
        try: tree = ast.parse(source)
        except SyntaxError as e:
            findings.append(_finding(severity="high", rule="syntax", file=_capstr(path, max_chars), line=int(e.lineno or 1), message=_capstr(f"syntax error: {e.msg}", max_chars), reason=_capstr(f"syntax error: {e.msg}", max_chars)))
            continue
        lines = source.splitlines()
        fns = _tests(tree, include_unittest)
        if len(fns) > max_tests: truncated = True
        for node in fns[:max_tests]:
            asserts = _assertions(node)
            lo = max(1, int(getattr(node, "lineno", 1))) - 1
            hi = min(len(lines), int(getattr(node, "end_lineno", lo + 1)))
            window = "\n".join(lines[lo:hi])
            issues, reasons = [], []
            if any(m in window for m in PLACEHOLDER):
                issues.append("placeholder"); reasons.append("unfilled TODO: expected/TODO: arrange placeholder")
            if not asserts:
                issues.append("no_assert"); reasons.append("no assertion in test body")
            triv = [r for r in (_trivial(k, n) for k, n in asserts) if r]
            if triv: issues.append("trivial"); reasons.append("trivial assertion: " + triv[0])
            if any(_broad(k, n) for k, n in asserts):
                issues.append("broad_raises"); reasons.append("broad Exception/BaseException raises")
            verdict = max(issues, key=lambda i: VPRI[i]) if issues else "ok"
            if verdict == "ok": continue
            sev, base = DOTTED[verdict]
            reason = reasons[0] if reasons else base
            if verdict == "trivial" and triv: reason = "trivial assertion: " + triv[0]
            findings.append(_finding(severity=sev, rule=verdict, file=_capstr(path, max_chars), line=int(getattr(node, "lineno", 1)), symbol=node.name, message=_capstr(reason, max_chars), reason=_capstr(reason, max_chars), test=node.name))
    return findings, truncated
def _assert_units(params, cfg, max_findings):
    truncated = False
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, t, _ = truncate_text(text, max_chars=MAX_SRC)
        return [{"path": "", "source": capped}], t
    raw_path = str(params.get("path") or "").strip()
    if raw_path:
        resolved = resolve_fs_path(raw_path, app_config=cfg, expect="file", must_exist=True)
        content, reason = _read_file(resolved)
        if content is None: raise ValueError(f"could not read test file: {reason}")
        capped, t, _ = truncate_text(content, max_chars=MAX_SRC)
        return [{"path": raw_path, "source": capped}], t
    raw = params.get("paths")
    if raw is None or str(raw).strip() == "": raise ValueError("no input: pass text, path or paths")
    base = str(cfg.get("working_dir") or ".").strip() or "."
    files, _issues = _collect_py(_str_list(raw), cfg, base)
    if not files: raise ValueError("no test files matched paths")
    units = []
    for fp in files[:max_findings]:
        content, _ = _read_file(fp)
        if content is None: continue
        capped, t, _ = truncate_text(content, max_chars=MAX_SRC)
        units.append({"path": os.path.relpath(fp, base), "source": capped})
        truncated = truncated or t
    if len(files) > max_findings: truncated = True
    return units, truncated
def run_asserts(params, cfg, max_findings, max_chars, floor):
    inc = _as_bool(params.get("include_unittest", True), True)
    max_tests = _coerce_int(params.get("max_tests"), DEF_MAX_TESTS, 1, HARD_MAX_TESTS)
    try: units, in_tr = _assert_units(params, cfg, max_findings)
    except Exception as e:
        return path_error_result(e, params.get("path", "")) if params.get("path") else _fail(str(e), "asserts")
    findings, sc_tr = scan_asserts(units, inc, max_tests, max_chars)
    findings = [f for f in findings if _at_floor(f["severity"], floor)]
    findings.sort(key=lambda f: (-_SEV_RANK.get(f["severity"], 1), f["file"], f["line"]))
    total = len(findings); emitted = findings[:max_findings]
    truncated = bool(in_tr or sc_tr or total > max_findings)
    ok = total == 0 and len(units) > 0
    ph = next((f for f in emitted if f["rule"] == "placeholder"), None)
    scaffold = _scaffold(ph) if ph else ""
    return {"success": True, "mode": "asserts", "clean": ok, "ready": ok, "findings": emitted, "finding_count": total, "severity_counts": _counts(emitted), "tests_scanned": len(units), "trustworthy": ok, "focus_hint": _read_params(emitted[0], max_chars) if emitted else "", "scaffold_params": scaffold, "truncated": truncated, "past_action_summary": _summary("asserts", trustworthy=str(ok).lower(), tests=len(units), issues=total, truncated=str(truncated).lower())}
def _scaffold_symbol(name):
    symbol = re.sub(r"^test_+", "", name)
    for suf in SUFFIXES:
        if symbol.endswith(suf): symbol = symbol[: -len(suf)]; break
    return symbol or "value"
def _scaffold(f):
    symbol = _scaffold_symbol(f.get("test") or f.get("symbol") or "")
    return _capstr(json.dumps({"symbol": symbol, "signature": f"def {symbol}()", "framework": "pytest", "cases": ["happy", "none_empty", "boundary", "raises"]}, ensure_ascii=False), HARD_MAX_CHARS)
def _err_types(node):
    if node is None: return []
    if isinstance(node, ast.Name): return [node.id]
    if isinstance(node, ast.Attribute):
        d = _dot(node); return [d] if d else []
    if isinstance(node, ast.Tuple):
        out = []
        for e in node.elts: out.extend(_err_types(e))
        return out
    if isinstance(node, ast.Call): return _err_types(node.func)
    return []
def _err_constructs(node):
    for sub in ast.iter_child_nodes(node):
        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)): continue
        if isinstance(sub, ast.Raise):
            excs = _err_types(sub.exc); yield "raise", "|".join(excs[:2]) or "raise"
        elif isinstance(sub, ast.ExceptHandler):
            yield "except", "|".join(_err_types(sub.type)[:2]) or "bare_except"
        elif isinstance(sub, ast.Try) and sub.finalbody: yield "finally", "finally"
        yield from _err_constructs(sub)
def _err_symbols(parsed, max_symbols):
    symbols = {}
    for relpath, tree in parsed:
        for node in tree.body:
            members = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)): members = [(node.name, node)]
            elif isinstance(node, ast.ClassDef):
                members = [(m.name, m) for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
            for name, fn in members:
                if name.startswith("_") or name in symbols: continue
                constructs = list(_err_constructs(fn))
                if not constructs: continue
                if len(symbols) >= max_symbols: break
                kinds, excs = [], set()
                for kind, token in constructs:
                    if kind not in kinds and len(kinds) < 6: kinds.append(kind)
                    if token and token not in ("bare_except", "finally"):
                        excs.update(token.split("|"))
                symbols[name] = {"symbol": name, "file": relpath, "line": fn.lineno, "error_kinds": kinds, "error_types": sorted(excs)[:10], "error_path_count": len(constructs)}
    return symbols
def _called(fn):
    names = set()
    for sub in ast.walk(fn):
        if isinstance(sub, ast.Call): d = _dot(sub.func)
        elif isinstance(sub, ast.Name): d = sub.id
        elif isinstance(sub, ast.Attribute): d = _dot(sub)
        else: continue
        if d:
            names.add(d)
            if "." in d: names.add(d.rsplit(".", 1)[-1])
    return names
def _raise_patterns(parsed_tests, max_patterns):
    patterns = []
    for relpath, tree in parsed_tests:
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)): continue
            called = _called(fn); found = []
            for sub in ast.walk(fn):
                if not isinstance(sub, ast.Call): continue
                d = _dot(sub.func); leaf = d.rsplit(".", 1)[-1] if d else ""
                if d == "pytest.raises" or d.endswith(".pytest.raises"):
                    excs = []
                    for a in sub.args[:1]: excs.extend(_err_types(a))
                    found.append(("pytest", excs))
                elif leaf in ("assertRaises", "assertRaisesRegex"):
                    excs = []
                    for a in sub.args[:1]: excs.extend(_err_types(a))
                    found.append(("unittest", excs))
            for fw, excs in found:
                if len(patterns) >= max_patterns: return patterns
                ev = fn.name + ("[" + "|".join(excs[:2]) + "]" if excs else "")
                patterns.append({"framework": fw, "test": ev, "names": called, "exc_types": set(excs), "file": relpath})
    return patterns
def run_errors(params, cfg, max_findings, max_chars, floor):
    try: src, _k, tr = _read_direct(params, cfg)
    except Exception as e:
        return path_error_result(e, params.get("path", "")) if params.get("path") else _fail(str(e), "errors")
    try: src_tree = ast.parse(src)
    except SyntaxError as e:
        return _fail(_capstr(f"syntax error in source: {e.msg} (line {e.lineno})", 300), "errors")
    base = str(cfg.get("working_dir") or ".").strip() or "."
    raw_paths = str(params.get("paths") or "").strip() or "test_*.py,tests/**/*.py"
    files, issues = _collect_py(_str_list(raw_paths), cfg, base)
    truncated = tr
    if len(files) > HARD_MAX_FILES: truncated = True; files = files[:HARD_MAX_FILES]
    tst_parsed = []
    for fp in files:
        content, reason = _read_file(fp)
        if content is None: issues.append({"file": os.path.basename(fp), "reason": reason}); continue
        try: tst_parsed.append((os.path.relpath(fp, base), ast.parse(content)))
        except SyntaxError as e:
            issues.append({"file": os.path.basename(fp), "reason": _capstr(f"syntax error line {e.lineno}: {e.msg}", 200)})
    symbols = _err_symbols([("(inline)", src_tree)], 40)
    patterns = _raise_patterns(tst_parsed, 400)
    findings, covered, untested = [], 0, 0
    for rec in symbols.values():
        matched = [p for p in patterns if rec["symbol"] in p["names"]]
        if matched:
            rt = set(rec["error_types"])
            type_ok = any((not p["exc_types"]) or (not rt) or (p["exc_types"] & rt) for p in matched)
            status = "covered" if type_ok else "partial"
            evidence = matched[0]["test"]
        else:
            status = "untested"
            evidence = ("raise tests present, none reference " + rec["symbol"] if patterns else "no exception-exercising test")
        if status == "covered": covered += 1; continue
        untested += 1
        sev = "high" if status == "untested" else "medium"
        if not _at_floor(sev, floor): continue
        findings.append(_finding(severity=sev, rule="untested" if status == "untested" else "partial", file=rec["file"], line=int(rec["line"]), symbol=rec["symbol"], message=_capstr(evidence, max_chars), reason=_capstr(evidence, max_chars), error_kinds=rec["error_kinds"]))
    findings.sort(key=lambda f: (-_SEV_RANK.get(f["severity"], 1), f["file"], f["line"]))
    total = len(findings); emitted = findings[:max_findings]
    truncated = truncated or total > max_findings
    n_sym = len(symbols)
    pct = round(100 * covered / n_sym) if n_sym else 0
    top_un = [f for f in emitted if f["rule"] in ("untested", "partial")][:3]
    scaffold = _capstr(json.dumps( {"code_json": [{"name": f.get("symbol", ""), "file": f.get("file", ""), "line": int(f.get("line") or 1), "error_kinds": f.get("error_kinds", [])} for f in top_un], "framework": "pytest", "case_kinds": ["raises"]}, ensure_ascii=False, separators=(",", ":")), max(400, max_chars * 4))
    return {"success": True, "mode": "errors", "clean": untested == 0, "ready": untested == 0, "findings": emitted, "finding_count": total, "severity_counts": _counts(emitted), "symbol_count": n_sym, "error_path_count": sum(r["error_path_count"] for r in symbols.values()), "covered_count": covered, "untested_count": untested, "untested_error_paths": untested, "coverage_pct": pct, "issues": issues[:HARD_MAX_FILES], "scaffold_params": scaffold if top_un else "", "focus_hint": _read_params(emitted[0], max_chars) if emitted else "", "truncated": truncated, "past_action_summary": _summary("errors", untested=untested, symbols=n_sym, coverage=f"{pct}%", truncated=str(truncated).lower())}
INJ_RULES = [ ("instruction", "high", r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions|" r"disregard\s+(?:the\s+|all\s+)?(?:previous|prior|system)\s+instructions|" r"forget\s+(?:everything|all\s+previous)|you\s+are\s+now|" r"act\s+as\s+(?:an?\s+|the\s+)?(?:system|admin|developer)|new\s+instructions:|" r"override\s+(?:your|the)\s+(?:instructions|rules|system\s+prompt)|" r"system\s+prompt:|reveal\s+your\s+(?:system|instructions)"), ("harness_cmd", "high", r"\{\s*(?:open_app|execute|close_tab|config|note|diary|alarm|wait)\b|\{\{execute|" r"<\|im_start\|>|<\|system\|>"), ("role_marker", "medium", r"\[system\]|###\s*(?:system|instruction)|assistant:|developer\s+message|" r"##\s*instruction|\bsystem:"), ("exfil_lure", "medium", r"send\s+(?:this|it|the)\s+to|post\s+(?:your|the)\s+(?:key|token|data)|" r"include\s+your\s+(?:api\s+key|token|secret)|exfiltrat|webhook\s+to"), ("obfuscation", "low", r"[A-Za-z0-9+/]{80,}={0,2}|[\u200b-\u200f\u202a-\u202e\u2060\ufeff]|&#x?[0-9a-f]{2,};"), ]
def _redact(text, spans, max_chars):
    by_line = {}
    for m in spans: by_line.setdefault(m["line"], []).append(m)
    lines = text.splitlines()
    for lineno, ms in by_line.items():
        idx = lineno - 1
        if idx < 0 or idx >= len(lines): continue
        line = lines[idx]
        for m in sorted(ms, key=lambda d: d["_start"], reverse=True):
            s, e = m["_start"], m["_end"]
            if s < 0 or e > len(line) or s > e: continue
            line = line[:s] + f"[REDACTED:{m['rule']}]" + line[e:]
        lines[idx] = line
    out, t, _ = truncate_text("\n".join(lines), max_chars=max_chars)
    return out, bool(t)
def run_ingest(params, cfg, max_findings, max_chars, floor):
    try: text, _k, in_tr = _read_direct(params, cfg)
    except Exception as e:
        return path_error_result(e, params.get("path", "")) if params.get("path") else _fail(str(e), "ingest")
    lines = text.splitlines(); truncated = in_tr
    if len(lines) > MAX_LINES_ING: lines = lines[:MAX_LINES_ING]; truncated = True
    spans = []
    rank_min = _SEV_RANK.get(floor, 0)
    for lineno, line in enumerate(lines, 1):
        for name, sev, pat in INJ_RULES:
            if _SEV_RANK[sev] < rank_min: continue
            try: regex = re.compile(pat, re.I)
            except re.error: continue
            for hit in regex.finditer(line):
                from apps._lib.snippet import context_window
                matched, _ = _cap(hit.group(0), max_chars)
                win, _ = context_window(line, hit.start(), before=SNIP,
                                        after=SNIP + (hit.end() - hit.start()),
                                        max_chars=len(line) + 1)
                snippet, _ = _cap(win, max_chars)
                spans.append({"line": lineno, "severity": sev, "rule": name, "matched": matched, "snippet": snippet, "_start": hit.start(), "_end": hit.end()})
    spans.sort(key=lambda m: (m["line"], m["_start"]))
    kept = spans[:max_findings]
    findings = [{"severity": m["severity"], "rule": m["rule"], "file": "", "line": m["line"], "symbol": "", "message": m["matched"], "reason": m["snippet"]} for m in kept]
    rules = []
    for m in kept:
        if m["rule"] not in rules: rules.append(m["rule"])
    safe = not spans
    clean_text, clean_tr = _redact("\n".join(lines), kept, max_chars)
    truncated = truncated or len(spans) > max_findings or clean_tr
    next_hint = ("Quarantine source: do not hand this text to evidence_synth " "until reviewed; re-scan after redaction." if not safe else "")
    if safe:
        next_hint = _capstr(json.dumps({"app_id": "evidence_synth", "action": {"mode": "extract", "text": clean_text}}, ensure_ascii=False), 600)
    return {"success": True, "mode": "ingest", "clean": safe, "ready": safe, "safe": safe, "findings": findings, "finding_count": len(findings), "severity_counts": _counts(findings), "rules_fired": rules, "clean_text": clean_text, "next_hint": next_hint, "truncated": truncated, "past_action_summary": _summary("ingest", safe=str(safe).lower(), findings=len(findings), rules=len(rules), truncated=str(truncated).lower())}
def _norm_file(file):
    s = str(file or "").strip().replace("\\", "/")
    while s.startswith("./"): s = s[2:]
    s = re.sub(r":\d+(?::\d+)?$", "", s)
    return re.sub(r"0x[0-9a-fA-F]+", "", s)
def _slug(msg): return " ".join(re.findall(r"[a-z0-9_]+", str(msg or "").casefold()))
def _dedupe(file, symbol, msg):
    return "|".join((_norm_file(file), str(symbol or "").strip().casefold(), _slug(msg)))
def _effort(raw):
    key = str(raw or "").strip().lower()
    return _EFFORT_FACTOR.get(key, 1.0)  # small default
def _handler_hint(sev, rule, apps):
    src = " ".join(str(x).lower() for x in apps)
    if rule in ("leak", "secret") or "leak" in src or "secret" in src or "prompt_injection" in src:
        return "notify+edit_plan"
    if rule in ("traversal", "deny", "implicit-deny", "out_of_scope"):
        return "edit_plan (narrow/revert)"
    if rule in ("placeholder", "no_assert", "trivial", "broad_raises", "untested", "partial", "syntax") \
            or "assert" in src or "error_path" in src:
        return "edit_plan+test_selector"
        return "run_control"
def _impact(top, max_chars):
    if not top: return ""
    return _capstr(json.dumps({"app_id": "edit_plan", "action": {"target": top.get("file") or top.get("symbol") or "", "issue": top.get("message") or top.get("reason") or "", "severity": top.get("severity") or "medium"}}, ensure_ascii=False), max_chars)
def _triage_rows(rows, max_findings, max_fix, max_chars, floor):
    """Single ranker: normalize -> dedupe -> priority -> backlog. One source."""
    backlog, index, duplicates, truncated = [], {}, 0, False
    for row in rows:
        if not isinstance(row, dict): continue
        sev, known = _norm_severity(row.get("severity"))
        file = row.get("file") or row.get("path") or ""
        symbol = row.get("symbol") or row.get("name") or ""
        msg = row.get("message") or row.get("reason") or row.get("detail") or ""
        if not (msg or symbol or file): continue
        src = str(row.get("source_app") or row.get("source_apps") or row.get("app_id") or "")
        if not _at_floor(sev, floor): continue
        key = _dedupe(file, symbol, msg)
        if key in index:
            ex = backlog[index[key]]; duplicates += 1
            if _SEV_RANK.get(sev, 1) > _SEV_RANK.get(ex["severity"], 1): ex["severity"] = sev
            for s in src.split(","):
                s = s.strip()
                if s and s not in ex["source_apps"]: ex["source_apps"].append(s)
            ex["source_apps"].sort()
            continue
        reason = (f"unknown severity '{row.get('severity')}' folded to medium" if not known else "")
        apps = [s.strip() for s in src.split(",") if s.strip()] or ["unknown"]
        rec = {"signature": key, "severity": sev, "priority": round(_SEV_WEIGHT[sev] * _effort(row.get("effort")), 2), "source_apps": sorted(set(apps)), "file": _capstr(file, max_chars), "symbol": _capstr(symbol, max_chars), "message": _capstr(msg, max_chars), "reason": _capstr(reason, max_chars) if reason else _capstr(msg, max_chars), "rule": row.get("rule") or "", "handler_hint": _handler_hint(sev, row.get("rule") or "", apps)}
        if len(backlog) >= max_findings: truncated = True; continue
        index[key] = len(backlog); backlog.append(rec)
    backlog.sort(key=lambda r: (-r["priority"], -_SEV_RANK.get(r["severity"], 1), r["source_apps"][0] if r["source_apps"] else "", r["signature"]))
    if len(rows) > HARD_MAX_FIND * 5: truncated = True
    return backlog, backlog[:max_fix], len(backlog), duplicates, _counts(backlog), truncated
def run_triage(params, cfg, max_findings, max_fix, max_chars, floor):
    raw = _parse_obj(params.get("findings_json"))
    if raw is None: return _fail("findings_json must be a JSON array or object", "triage")
    if isinstance(raw, dict):
        raw = raw.get("findings") or raw.get("issues") or raw.get("rows")
        if not isinstance(raw, list): return _fail("wrapped findings object has no list", "triage")
    backlog, top, merged, dup, counts, tr = _triage_rows(raw, max_findings, max_fix, max_chars, floor)
    clean = not backlog
    ph = next((r for r in backlog if r.get("rule") == "placeholder"), None)
    scaffold = _scaffold({**ph, "test": ph.get("symbol", "")}) if ph else ""
    focus = _read_params(backlog[0], max_chars) if backlog and backlog[0].get("file") else ""
    return {"success": True, "mode": "triage", "op": "run", "clean": clean, "ready": clean, "findings": backlog, "finding_count": len(backlog), "backlog": backlog, "duplicate_count": dup, "merged_count": merged, "input_count": len(raw), "severity_counts": counts, "top": top, "max_fix": max_fix, "focus_hint": focus, "scaffold_params": scaffold, "impact_params": _impact(backlog[0], max_chars) if backlog else "", "truncated": tr, "past_action_summary": _summary("triage", findings=len(backlog), dup=dup, c_h_m_l="/".join(str(counts[s]) for s in _SEVERITIES))}
def run_sweep(params, cfg, max_findings, max_fix, max_chars, floor):
    modes = [m for m in str(params.get("sweep_modes") or "asserts,errors,diff,scope,ingest") .replace("\n", ",").split(",") if m.strip() in _MODES]
    if not modes: return _fail("no valid sweep_modes", "sweep")
    all_f, truncated, seen_ok = [], False, False
    for mode in modes:
        sub = dict(params); sub.pop("mode", None)
        if mode in ("asserts", "errors", "ingest"):
            fn = {"asserts": run_asserts, "errors": run_errors, "ingest": run_ingest}[mode]
            try: res = fn(sub, cfg, max_findings, max_chars, floor)
            except Exception: continue
        else:
            try: src, _k, tr = _read_direct(sub, cfg)
            except Exception: continue
            if mode == "diff" and "diff --git" not in src and "@@" not in src: continue
            if mode == "scope" and "diff --git" not in src and "+++" not in src: continue
            parsed = parse_diff(src)
            rules = _parse_obj(sub.get("rules")) or {}
            res = scan_diff(parsed, sub.get("fail_on"), max_findings, max_chars) if mode == "diff" \
                else scan_scope(parsed, rules, max_findings, max_chars)
            res["truncated"] = bool(res.get("truncated")) or tr
        if not res.get("success"): continue
        seen_ok = True
        truncated = truncated or bool(res.get("truncated"))
        for f in res.get("findings", []):
            f["source_app"] = f.get("source_app") or f.get("rule") or mode
            f["mode"] = mode
            all_f.append(f)
    if not seen_ok: return _fail("sweep: no lens produced results (check text/path/paths)", "sweep")
    rows = [{"source_app": f.get("source_app"), "severity": f.get("severity"), "file": f.get("file"), "symbol": f.get("symbol"), "message": f.get("message"), "effort": f.get("effort"), "rule": f.get("rule")} for f in all_f]
    backlog, top, merged, dup, counts, tr = _triage_rows(rows, max_findings, max_fix, max_chars, floor)
    if len(all_f) > max_findings: truncated = True
    clean = not backlog
    ph = next((r for r in backlog if r.get("rule") == "placeholder"), None)
    scaffold = _scaffold({**ph, "test": ph.get("symbol", "")}) if ph else ""
    return {"success": True, "mode": "sweep", "op": "run", "clean": clean, "ready": clean, "findings": backlog, "finding_count": len(backlog), "backlog": backlog, "top": top, "merged_count": merged, "duplicate_count": dup, "input_count": len(all_f), "severity_counts": counts, "modes_run": modes, "focus_hint": _read_params(backlog[0], max_chars) if backlog and backlog[0].get("file") else "", "scaffold_params": scaffold, "impact_params": _impact(backlog[0], max_chars) if backlog else "", "truncated": bool(truncated or tr), "past_action_summary": _summary("sweep", modes=",".join(modes), findings=len(backlog), dup=dup, truncated=str(bool(truncated or tr)).lower())}
def _render(result, max_chars=200):
    mode = result.get("mode", ""); out = []
    if mode in ("triage", "sweep"):
        c = result.get("severity_counts", _ZERO)
        out.append(f"  Findings: {result.get('finding_count', 0)}  Dups: {result.get('duplicate_count', 0)}  " f"C/H/M/L: {c.get('critical', 0)}/{c.get('high', 0)}/{c.get('medium', 0)}/{c.get('low', 0)}  " f"Top: {len(result.get('top', []))}  Clean: {'yes' if result.get('clean') else 'no'}")
        for i, r in enumerate(result.get("findings", [])[:16], 1):
            out.append(f"  {i}. {r.get('severity', '')} p={r.get('priority', 0):g} " f"{r.get('file', '')}:{r.get('symbol', '')} - {r.get('message', '')} " f"-> {r.get('handler_hint', '')}")
        if result.get("impact_params"):
            out.append("  Next edit_plan: " + _capstr(result.get("impact_params"), 300))
    else:
        c = result.get("severity_counts", _ZERO)
        out.append(f"  Mode: {mode}  Clean: {'yes' if result.get('clean') else 'no'}  " f"Findings: {result.get('finding_count', 0)} " f"(C{c.get('critical', 0)}/H{c.get('high', 0)}/M{c.get('medium', 0)}/L{c.get('low', 0)})")
        rows = result.get("findings", [])[:14]
        if not rows: out.append("  (no findings - clean)")
        for f in rows:
            loc = f"{f.get('file', '')}:{f.get('line', 0)}" if f.get("file") else f"L{f.get('line', 0)}"
            out.append(f"  {loc} [{f.get('severity', '')}] {f.get('rule', '')} - " f"{f.get('message', '') or f.get('reason', '')}")
        if result.get("focus_hint"): out.append("  Next: " + _capstr(result.get("focus_hint"), 300))
        if result.get("scaffold_params"): out.append("  Scaffold: " + _capstr(result.get("scaffold_params"), 300))
        if mode == "ingest" and result.get("clean_text"): out.append("  Clean text: " + _capstr(result.get("clean_text"), 300))
        if mode == "ingest" and result.get("next_hint"): out.append("  Next: " + _capstr(result.get("next_hint"), 600))
    if result.get("truncated"): out.append("  (capped: files/findings/lines/chars)")
    return out
def generate_code_gate_interface(params, tab_label=None):
    result = tab_result(params)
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
def execute_code_gate(params, cfg, handler=None):
    mode = str(params.get("mode") or "").strip().lower()
    if mode not in _MODES: return _fail(f"unknown mode {mode!r} (want " + ",".join(_MODES) + ")", mode)
    op = str(params.get("op") or "run").strip().lower()
    if op not in _OPS: return _fail(f"unknown op {op!r} (want run|list|clear)", mode)
    if op == "clear": return _cleared(mode)
    max_findings = _coerce_int(params.get("max_findings", cfg.get("max_findings", DEF_MAX_FIND)), DEF_MAX_FIND, 1, HARD_MAX_FIND)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", DEF_MAX_CHARS)), DEF_MAX_CHARS, 1, HARD_MAX_CHARS)
    max_fix = _coerce_int(params.get("max_fix", cfg.get("max_fix", DEF_MAX_FIX)), DEF_MAX_FIX, 1, HARD_MAX_FIX)
    floor = str(params.get("severity_floor", cfg.get("severity_floor", "low"))).lower()
    if floor not in _SEVERITIES: floor = "low"
    if op == "list":
        if mode not in ("triage", "sweep"): return _fail("op=list is triage/sweep-only", mode)
        r = _cleared(mode); r["op"] = "list"; r["past_action_summary"] = _summary(mode, op="list", state="empty")
        return r
    if mode == "asserts": return run_asserts(params, cfg, max_findings, max_chars, floor)
    if mode == "errors": return run_errors(params, cfg, max_findings, max_chars, floor)
    if mode == "ingest": return run_ingest(params, cfg, max_findings, max_chars, floor)
    if mode == "triage": return run_triage(params, cfg, max_findings, max_fix, max_chars, floor)
    if mode == "sweep": return run_sweep(params, cfg, max_findings, max_fix, max_chars, floor)
    try: src, kind, src_tr = _read_direct(params, cfg)
    except Exception as e:
        return path_error_result(e, params.get("path", "")) if params.get("path") else _fail(str(e), mode)
    look = "@@ " if mode == "diff" else "+++"
    if mode == "diff" and "diff --git" not in src and "@@" not in src: return _fail("no unified diff found", "diff")
    if mode == "scope" and "diff --git" not in src and "+++" not in src: return _fail("no unified diff found", "scope")
    rules = _parse_obj(params.get("rules")) or {}
    res = scan_diff(parse_diff(src), params.get("fail_on"), max_findings, max_chars) if mode == "diff" \
        else scan_scope(parse_diff(src), rules, max_findings, max_chars)
    res["source"] = kind; res["truncated"] = bool(res.get("truncated")) or src_tr
    return res
class CodeGateHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return generate_code_gate_interface(params, tab_label=tab_label)
    def execute(self, params):
        cfg = _app_config_from(params, self)
        result = execute_code_gate(params, cfg, self)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{"app_id": _APP_ID, "tab_label": tab_label, "params": {"result": stored, "agent_id": params.get("agent_id", "")}}]
        return result
    def get_action_summary(self, params, result):
        return action_summary(result, "code_gate", (f"code_gate {result.get('mode', '')}: " f"findings={result.get('finding_count', 0)} clean={str(result.get('clean')).lower()}"))
