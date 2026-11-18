# [P2] Relative display-path canonicalizer `_display_path` duplicated across six apps (already drifting)

- Status: open
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/complexity_audit/handler.py:220`
  - `apps/dead_symbol_scan/handler.py:218`
  - `apps/dup_code_scan/handler.py:217`
  - `apps/dep_guard/handler.py:234`
  - `apps/repo_map/handler.py:139`
  - `apps/test_selector/handler.py:114`

## Problem

Six apps reimplement the same "shorten an absolute path to a POSIX-style
relative path for display, fall back to the basename when it is outside the
base" helper:

```python
def _display_path(fp: str, base: str) -> str:
    rel = os.path.relpath(fp, base)
    return rel.replace(os.sep, "/") if not rel.startswith("..") else os.path.basename(fp)
```

The three byte-identical copies are `complexity_audit`, `dead_symbol_scan`,
`dup_code_scan`. The other three have already drifted: `dep_guard` uses a
slightly different form, `repo_map:139-144` adds a `ValueError` guard around
`os.path.relpath`, and `test_selector:114-115` drops the `..`→basename
fallback entirely (so paths outside the base leak as `../../...` into the
interface — a small observability/consistency divergence).

This is distinct from `#130` (path **containment** via `commonpath`),
`#151` (**URL** canonicalization), and `#005`'s `fs.py::normalize_path`
(returns an **absolute** path, no rendering). None covers "render a path
relative to a base for human-facing output."

## Why it matters (vision link)

VISION.md:34 — "Leverage: missing shared helpers in `apps/_lib/` that N apps
reimplement." The drift across copies is exactly the divergence shared
helpers are meant to prevent. COORDINATION.md:22-24 — gate owns `apps/_lib/`.

## Suggested fix

Gate adds `apps/_lib/fs.py::display_path(path, base) -> str` with documented
behavior: POSIX separators, basename fallback for paths outside `base` or
when `relpath` raises `ValueError`. The six apps import it and delete their
local copies, with `test_selector` adopting the basename fallback (note the
behavior change). Record the request in `proposals/_lib-requests.md` first,
since only gate edits `_lib/`. Observe one smoke per touched app via
`tests/sim_observe.py` and confirm rendered paths look the same.

## Builder notes
(leave empty; builder fills in what it did + commit)
