from __future__ import annotations
"""code_scan modes_sast: _call_name
_snippet
_enclosing
run_sast (split from handler.py, issue #349)."""
import ast, fnmatch, glob, json, math, os, re, sys, time
from collections import Counter
from typing import Optional
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path

from apps.code_scan._shared import *  # noqa: F401,F403

def _call_name(func):
    if isinstance(func, ast.Name): return func.id
    if isinstance(func, ast.Attribute):
        parts = [func.attr]
        cur = func.value
        while isinstance(cur, ast.Attribute): parts.append(cur.attr); cur = cur.value
        if isinstance(cur, ast.Name): parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""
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
