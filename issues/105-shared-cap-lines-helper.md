# [P2] `_cap_lines` interface-line cap reimplemented verbatim in four apps; no shared helper

- Status: done
- Area: leverage
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `apps/feed_reader/handler.py:303-307` (use at `:340`)
  - `apps/html_to_text/handler.py:199-203` (use at `:253`)
  - `apps/http_api/handler.py:279-283` (use at `:319`)
  - `apps/source_notebook/handler.py:236-240` (use at `:288`)
  - `apps/_lib/output.py` has `truncate_text`/`truncate_lines` but no list-based cap

## Problem
Four net-dept apps carry a byte-identical helper:

```python
def _cap_lines(lines: list[str], limit: int = _INTERFACE_LINES) -> list[str]:
    if len(lines) <= limit:
        return lines
    return lines[: limit - 1] + [f"  ... ({len(lines) - limit + 1} more lines omitted)"]
```

`apps/_lib/output.py`'s `truncate_text`/`truncate_lines` (from #012) operate on *text*, return tuples, and emit a different marker, so they are not a substitute for this list-in/list-out helper. No existing issue or proposal mentions `_cap_lines`.

## Why it matters (vision link)
VISION.md:34 "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." Four identical copies is a clear extraction target.

## Suggested fix
Gate adds `apps/_lib/output.py::cap_lines(lines: list[str], limit: int = 50) -> list[str]` with the exact body above; the four net handlers import it and delete their local copies, passing their existing `_INTERFACE_LINES` constant as `limit`. No rendered-output change, so observe one smoke per app that the truncated marker still appears. (Gate is sole editor of `apps/_lib`.)

## Builder notes

Shared-helper issue; `apps/_lib/output.py` is gate-owned, so no `_lib/` edit.
The four named copies were checked with AST extraction and are byte-identical —
same typed signature, same default `limit=_INTERFACE_LINES`, same two-space
`... (N more lines omitted)` marker. All four apps also declare
`_INTERFACE_LINES = 50` and call `join_lines(_cap_lines(...))`. There was
therefore no local drift to de-drift, so the complete local action this run was
filing the missing request: `REQUEST: apps/_lib/output.py — cap_lines
list-in/list-out line cap (issue #105)` appended to `proposals/_lib-requests.md`
with the exact body, all four call sites, a note that the auditor's
`source_notebook` reference is stale (`patch_apply` carries the fourth copy),
and a gate-acceptance note (imports pass each app's `_INTERFACE_LINES`; rendered
output byte-identical). Distinct from the text-oriented `truncate_text`/
`truncate_lines` helpers and the #050/#089 requests. No core/`_lib`/README/
BATCH-QUEUE/queue edits and no app-handler changes (nothing to change locally).

Verified: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`);
`python3 -m pytest tests/test_apps_file_search.py -q` shows no new failures.

Commit: `fix: 105-shared-cap-lines-helper`
