# [P2] Path-containment check duplicated in three apps while `_lib/path_guard.py` keeps it private

- Status: done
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

Shared-helper issue (build/test): `apps/_lib/` is gate-owned (COORDINATION.md
line 19), so no `_lib/` edit. Verified the live tree: all three named apps still
carry the exact issue-era `_within` body — `call_site_audit:93`, `code_grep:89`
(issue snapshot said 81; the function now sits at 89), `code_outline:64` — and
gate's `apps/_lib/path_guard.py:67` `_is_within` is byte-identical. No drift, so
no behavior-changing local rewrite: the app-local `_within` copies remain the
local implementation until gate lands the public helper (same request-only
pattern as #105/#106/#122).

Filed `REQUEST: apps/_lib/path_guard.py — public is_within(path, root) (issue
#130)` in `proposals/_lib-requests.md`: gate exposes `is_within` (with an
`_is_within` alias for in-lib callers), the three apps import it and drop their
local copies; output must stay byte-identical. Distinct from #005 and #098.

Verified: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`,
including the code_grep/code_outline call_site_audit path-guard smokes);
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
failures. No `apps/_lib/`, core, README, BATCH-QUEUE or queue edits.

Commit: `fix: 130-shared-path-containment-helper`
