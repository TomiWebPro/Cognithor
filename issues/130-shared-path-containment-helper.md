# [P2] Path-containment check duplicated in three apps while `_lib/path_guard.py` keeps it private

- Status: open
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/call_site_audit/handler.py:93-97` (`_within`)
  - `apps/code_grep/handler.py:81-85` (`_within`)
  - `apps/code_outline/handler.py:64-68` (`_within`)
  - `apps/_lib/path_guard.py:67-71` (private `_is_within`)

## Problem

Three read-only code-scanning apps copy a containment check that already
exists in `_lib/path_guard.py` — but only as an underscore-private function
they cannot import:

```python
# apps/code_grep/handler.py:81-85 (identical in call_site_audit, code_outline)
def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False

# apps/_lib/path_guard.py:67-71
def _is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False
```

This is exactly the case a public shared helper should solve. Distinct from
#005 (`format_size`/`normalize_path`) and #098 (network destination
validation).

## Why it matters (vision link)

VISION.md:34 (Leverage) and COORDINATION.md:24 rule 2 — gate owns `apps/_lib/`,
so the fix is a proposal request, not a builder edit to the lib.

## Suggested fix

Gate exposes a public `apps/_lib/path_guard.py::is_within(path, root) -> bool`
(rename/wrap `_is_within`), then the three apps import it and delete their local
copies. No output change; observe one path-guard/caps smoke per app.

## Builder notes
(leave empty; builder fills in what it did + commit)
