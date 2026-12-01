from __future__ import annotations
"""code_scan modes_dead: _decorator_name
_base_names
run_dead (split from handler.py, issue #349)."""
import ast, fnmatch, glob, json, math, os, re, sys, time
from collections import Counter
from typing import Optional
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path

from apps.code_scan._shared import *  # noqa: F401,F403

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
