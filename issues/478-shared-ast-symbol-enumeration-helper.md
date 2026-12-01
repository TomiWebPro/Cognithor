# [P2] AST module symbol enumeration (funcs/classes/methods → dotted names, visibility filter, capped rows) reimplemented in 5 code-inspection apps

- Status: done
- Area: leverage
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27)
- App/core paths:
  - `apps/api_diff/handler.py:201-238` (`_collect_file_surface()`)
  - `apps/code_outline/handler.py:138-167` (`_walk_symbols()` / `_collect_symbols()`)
  - `apps/test_coverage_map/handler.py:280-310` (`_collect_symbols()`)
  - `apps/code_scan/handler.py:645-656` (`_functions()`, plus a second inline variant in the dead-code scan)
  - `apps/repo_map/handler.py:310-341` (`_parse_module()` symbol walk)
  - `apps/_lib/` contains only `fs.py`, `interface.py`, `output.py`, `path_guard.py` — no AST helper

## Problem

Five code-inspection handlers independently reimplement the same ~25-35 line
algorithm: parse a module's `ast` tree, enumerate top-level
`FunctionDef` / `AsyncFunctionDef` / `ClassDef`, recurse into class bodies to
emit methods with dotted `Class.method` qualnames, filter private names, and
enforce a symbol cap with a `truncated` flag. Representative copies:

```python
# apps/api_diff/handler.py:201-218
def _collect_file_surface(tree, relpath, public_only, respect_all, symbols, max_symbols):
    def visible(name): return bool(name) and (not public_only or not name.startswith("_"))
    def add(name, kind, sig):
        if not visible(name) or name in symbols: return
        if len(symbols) >= max_symbols: truncated = True; return
        symbols[name] = {...}
    for child in tree.body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)): add(...)
        elif isinstance(child, ast.ClassDef):
            add(child.name, "class", None)
            for member in child.body: ... add(f"{child.name}.{member.name}", "method", ...)
```

`apps/test_coverage_map/handler.py:280-310` is the same shape with an
`include_private` flag and a `qualname` keyed dict;
`apps/code_outline/handler.py:138-167` recurses with a dotted-name stack;
`apps/code_scan/handler.py:645-656` uses `ast.iter_child_nodes` with a class
stack; `apps/repo_map/handler.py:310-341` walks `tree.body` into `defs` /
`classes` / `imports` lists. The contracts have already drifted: `api_diff` /
`code_scan` use `public_only`, `test_coverage_map` uses `include_private`;
output shape varies (dict keyed by name vs qualname vs list of rows, sorted or
not); only some copies enforce `max_symbols`; recursion into nested functions
differs; and only two honor `__all__`.

This is distinct from #160 (now done), which requested only the AST signature
*renderer* — and even that helper never landed in `apps/_lib/`. It is also
distinct from #221 (guarded file-tree walker), #141 (glob anchor), #120
(source-text loader), and #130 (path containment). `grep -rn 'collect_symbols\|ast_utils\|qualname\|public_only\|include_private\|AST symbol'`
over `issues/` and `proposals/_lib-requests.md` finds no helper request for
this algorithm.

## Why it matters (vision link)

VISION.md:34-36 — "Leverage: missing shared helpers in `apps/_lib/` that N
apps reimplement." COORDINATION.md:5 forbids handlers importing each other and
COORDINATION.md:19,24 make the gate the sole editor of `apps/_lib/`, so a new
code-inspection app can only copy this algorithm again. Five already-divergent
copies mean a fix to visibility/cap semantics must be applied five times and
the apps' symbol-surface views will keep disagreeing.

## Suggested fix

Under `apps/_lib/` (gate-owned), add a small helper — e.g.
`ast_utils.py::collect_symbols(tree, *, include_private, max_symbols, respect_all, sig_fn)`
— that owns the `tree.body` walk, class/method dotted qualname construction,
private-name filter, `__all__` handling, dedupe and cap/truncated flag. Let
each app keep its own row shape and signature function by passing `sig_fn`.
Migrate the five handlers above to it (plus the second inline `code_scan`
variant), preserving each app's current output fields so its tab contract does
not change. This is app-side only; no frozen-core edits.

Verify via `tests/sim_observe.py` smoke on `api_diff`, `code_outline`,
`test_coverage_map`, `code_scan` and `repo_map`: read each tab and confirm the
symbol listing and truncated marker still match before/after.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.

