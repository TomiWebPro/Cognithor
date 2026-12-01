from __future__ import annotations
"""code_scan modes_clones: _tokenize
text_shingles
dice_shared
dice
jaccard
run_clones (split from handler.py, issue #349)."""
import ast, fnmatch, glob, json, math, os, re, sys, time
from collections import Counter
from typing import Optional
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path

from apps.code_scan._shared import *  # noqa: F401,F403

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
