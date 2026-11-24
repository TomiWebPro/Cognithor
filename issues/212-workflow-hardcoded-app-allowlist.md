# [P1] workflow hardcodes a 16-app allowlist — 58 of 74 live apps are silently unusable as stages

- Status: open
- Area: vision
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/workflow/handler.py:19-29` (`_ALLOWED_APPS`, 16 hard-coded app ids)
  - `apps/workflow/handler.py:83-99` (`_custom_steps`, `if app_id not in _ALLOWED_APPS: continue`)
  - `core/app/app_manager.py:900-916` (`process_tab_operations` already rejects uninstalled/disabled apps with a caught `ValueError` — see #034)

## Problem

`recipe=custom` stages are filtered through a static set:

```python
_ALLOWED_APPS = {
    "file_search", "read_from_file", "write_to_file", "edit_file", "list_directory",
    "file_watch", "sqlite_query", "terminal", "fetch_url", "web_search", "feed_reader",
    "http_api", "pdf_reader", "csv_table", "image_describe", "workflow",
}
...
if app_id not in _ALLOWED_APPS:
    continue                      # handler.py:99 — no result row, no error
```

Counting `apps/*/manifest.py` gives **74 live apps**; the allowlist contains
16 (including `workflow` itself), leaving **58 excluded** — every newer
composition/coding app (`answer`, `git`, `python_sandbox`, `code_scan`,
`plan_rehearsal`, `run_control`, `run_diagnose`, `memory_search`, `notify`,
`reminder`, `cron_job`, …). A new app is auto-discovered by manifest + handler
with zero core edits, but a human asking `workflow` to compose it gets the stage
silently dropped: no tab, no plan row, no explanation in the interface.

The comment justifying the set ("an unknown app_id would make
`process_tab_operations` raise") is stale: since #034 that function wraps
`open_app` in `try/except ValueError` and skips unauthorized requests rather
than aborting the turn. So the allowlist both breaks extension-only growth and
duplicates a safety check core already performs.

## Why it matters (vision link)

VISION.md:12-15 and COORDINATION.md:6 make growth extension-only — a new
`apps/<id>/manifest.py + handler.py` must be usable without editing existing
apps; here every new app needs a hand edit to `workflow`'s catalog.
VISION.md:19-21 makes composed multi-step behavior the intended growth path,
so silencing 58 stages blocks the core use case. VISION.md:35 and :22-23
require a human to observe what happened via the simulator — a `continue` with
no error row is unobservable. COORDINATION.md:5 forbids app-to-app imports, so
the fix must use injected context/registry data, not another app.

## Suggested fix

In `apps/workflow/handler.py`, stop dropping stages by static id: derive the
permitted set from data already injected into the handler (the `_app_config`
tab config / installed-app information) where possible, and otherwise let
`process_tab_operations` enforce installed/enabled policy. For any stage that
is still rejected, append an explicit `rejected` row with the reason to the
plan/output instead of `continue`, so the human sees it in the rebuilt context.
Remove the now-stale justification comment. Verify by driving a custom recipe
with a newer app (e.g. `code_scan` or `run_control`) through
`python3 tests/sim_observe.py` and reading the context: the stage must open a
tab, or surface a visible rejection — never vanish silently. No core or
`apps/_lib/` edits are required.

## Builder notes

