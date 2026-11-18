# [P2] Non-dedup / set-returning `_split_names` coercion duplicated across seven apps (not served by #131's `str_list`)

- Status: open
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/api_diff/handler.py:67`
  - `apps/dead_symbol_scan/handler.py:80`
  - `apps/dep_guard/handler.py:84`
  - `apps/error_path_audit/handler.py:79`
  - `apps/test_coverage_map/handler.py:73`
  - `apps/code_grep/handler.py:55` (set variant)
  - `apps/code_outline/handler.py:38` (set variant)

## Problem

Seven apps reimplement the same delimiter-splitting param coercion,
`_split_names(value)`: accept a comma/newline string or a list/tuple/set,
strip each item, drop empties. Two variants already exist:

```python
# 5 apps — list, duplicates PRESERVED
def _split_names(value) -> list[str]:
    if value is None: return []
    if isinstance(value, str):
        parts = [p.strip() for p in value.replace("\n", ",").split(",")]
    elif isinstance(value, (list, tuple, set)):
        parts = [str(p).strip() for p in value]
    else:
        parts = [str(value).strip()]
    return [p for p in parts if p]

# 2 apps (code_grep, code_outline) — identical but returns a SET
return {p for p in parts if p}
```

This is **not** covered by #131. `#131` files the `_str_list` helper in a
disjoint set of apps (`call_site_audit`, `scope_guard`, `test_scaffold`) and its
proposed `apps/_lib/params.py::str_list(value, *, clean=None)` always dedupes
(`if s and s not in out`) and always returns a `list`. It therefore cannot
serve these seven callers — five need duplicate-preserving lists, two need a
`set`. Adding `_str_list` alone leaves all seven copies in place. The variants
have already begun to drift (list vs set return type), inviting further
divergence.

## Why it matters (vision link)

VISION.md:34 — "Leverage: missing shared helpers in `apps/_lib/` that N apps
reimplement." COORDINATION.md:22-24: apps import only `apps._lib.*`, and the
gate owns `_lib/`.

## Suggested fix

Gate extends the #131 helper (or adds a sibling) in `apps/_lib/params.py`:

```python
split_list(value, *, dedupe: bool = False, as_set: bool = False)
```

with the current strip/drop-empty semantics and a `clean` hook, so both the
list and set callers are served. The seven apps then import it and delete their
local copies, preserving each call site's current return type. Because the
gate owns `apps/_lib/`, builders must record the request in
`proposals/_lib-requests.md` and wait for the gate helper before migrating.
Observe one smoke per touched app (via `tests/sim_observe.py`) that list/set
params behave identically.

## Builder notes
(leave empty; builder fills in what it did + commit)
