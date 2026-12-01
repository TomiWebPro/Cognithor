from __future__ import annotations
"""code_scan modes_imports: _under_prefix
_find_cycles
run_imports (split from handler.py, issue #349)."""
import ast, fnmatch, glob, json, math, os, re, sys, time
from collections import Counter
from typing import Optional
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path

from apps.code_scan._shared import *  # noqa: F401,F403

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
