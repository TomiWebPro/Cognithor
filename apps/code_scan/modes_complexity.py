from __future__ import annotations
"""code_scan modes_complexity: _cyclomatic
_nesting
_functions
run_complexity (split from handler.py, issue #349)."""
import ast, fnmatch, glob, json, math, os, re, sys, time
from collections import Counter
from typing import Optional
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path

from apps.code_scan._shared import *  # noqa: F401,F403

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
