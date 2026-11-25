# [P1] workflow hardcodes a 16-app allowlist — 58 of 74 live apps are silently unusable as stages

- Status: done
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
Fixed newest-first on `build/test` as the second (last, per "max 2 issues")
issue of this run. App-local fix in `apps/workflow/handler.py` + `manifest.py`;
no core, `apps/_lib/`, README.md, BATCH-QUEUE.md or `queues/` edit.

- Removed the 16-id `_ALLOWED_APPS` constant and the `continue` that silently
  dropped custom stages. Any well-formed snake_case app id is now a valid
  stage; core's `process_tab_operations` remains the single install/enable
  choke point (it catches ValueError and skips unauthorized tabs — see #034),
  so no hand-maintained catalog is needed for a new app to be composable.
- Added `_config_app_list()` so injected `_app_config` can optionally narrow
  the set via `allowed_apps` / `denied_apps`. Stages filtered by that policy,
  or by validation (non-object step, invalid app id), now produce an explicit
  `rejected` row `{index, app_id, reason}` instead of vanishing: the row is in
  the result, in the plan text, in `past_action_summary` ("rejected N"), and
  in the rebuilt workflow tab interface. `manifest.py` gains a `rejected`
  output. Empty/malformed `stepsJson` still fails cleanly.

Observation (not wording assertions): drove custom recipes through the
simulator `_dispatch` path with the agent's newer apps installed —
`code_scan` + `run_control` stages now open real tabs (`tabs` shows both) and
`workflow` reports `success=True, steps=[code_scan, run_control]`. A recipe
with `"bad app!"` and a non-object step yields `rejected` for both with
visible reasons in the plan and context. An injected `allowed_apps` config
pre-filters and reports the dropped stage. `python3 tests/sim_observe.py` →
exit 0 (READ full output: `### launch_decision workflow_hint -> workflow:
success=True opened=4`, `### plan_rehearsal readiness->workflow: success=True
steps=2`, `OBSERVE SESSION COMPLETE`, no tracebacks). Baseline vs after:
`pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py
-q` = 22 passed before and after (plus `test_apps_workflow.py` = 25 passed)
— no new failures. One commit:
`fix: 212 workflow custom stages accept any installed app`.

Note: another run in this shared worktree concurrently restored
`apps/workflow/handler.py` mid-edit; the file was re-applied and verified
immediately before this commit.

