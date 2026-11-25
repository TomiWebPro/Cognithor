# [P1] `__list_apps__` catalog is uncapped and budget-exempt — largest block in every rebuilt context

- Status: done
- Area: waste
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/app/list_apps.py:26` (`list_enabled_agent_apps` — unbounded installed-app list)
  - `core/app/list_apps.py:35-48` — one line per installed app, **no cap on the number of apps** (only the per-app description is capped at `_DESC_MAX = 80`, line 12)
  - `core/app/list_apps.py:50` — returns the whole joined catalog
  - `core/app/app_manager.py:786` — `__list_apps__` is in `_SYSTEM_PERSISTENT_APPS`, so it is always open
  - `core/app/app_manager.py:1060-1066` (`_apply_context_budget` skips `rec.is_persistent or self._is_system_app(rec.app_id)`)
  - `core/app/app_manager.py:1091-1098` (`get_agent_context` regenerates every tab interface on every rebuild)

## Problem
`#045` compacted the catalog from ~5 lines/app to 1 line/app, but deliberately left the **app count** unbounded and left this tab exempt from the only global size guardrail. On current `main`, with 74 apps installed, measured context after a fresh rebuild:

```
=== context chars: 10485  lines: 102
  tab __list_apps__   chars=9271     <-- 88% of the entire context
  tab __notes__        chars=344
  tab __time__         chars=316
  tab __past_actions__ chars=206
  tab __diary__        chars=205
```

```python
# core/app/list_apps.py:35-48
for ia in installed:                      # no slice, no cap, no total-lines budget
    app = self._app_registry.get_app(ia.app_id)
    ...
    lines.append(f'  {{open_app:"{app.app_id}"}}{detail}')
return "\n".join(lines)                    # whole catalog, every turn
```

Because the tab is both persistent and `__`-prefixed, `_apply_context_budget()` (`app_manager.py:1062`) never compacts it, so the contribution grows linearly with every app the agent installs and has no upper bound at all.

Not a re-report of #045: that issue fixed *per-app verbosity* (5 lines → 1, description capped) and its builder notes explicitly kept "all 80 installed apps" visible. This is the distinct root cause — unbounded **count** plus **budget exemption** — which #045 did not address and which now dominates the prompt.

## Why it matters (vision link)
`VISION.md:24-25`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33`: "Waste: verbose interfaces, untruncated listings, duplicate context." A single always-on tab consuming ~88% of the rebuilt context starves task-relevant tabs and cannot be reduced by the existing compaction guardrail.

## Suggested fix
One-session fix in `core/app/list_apps.py` (no core redesign):
1. Bound the rendered catalog: cap the number of app lines (e.g. a small configurable `max_apps`) and emit a single trailing `(+N more — execute list_apps to see all)` marker. Keep `{open_app:"<id>"}` forms parseable so discovery still works.
2. Let `execute()` return the full app list/count (`app_count` already exists at `:58`) so a human/agent can request the rest on demand — the tab shows a bounded view, the full catalog stays observable through the simulator.
3. Alternatively or additionally, make `__list_apps__` eligible for assembly-time compaction with a dedicated "catalog compacted" marker instead of the generic body collapse (do not let the generic `_compact_tab_section` hide the command hints entirely).
4. Observe via `python -m cli_service.server -s` / `tests/sim_observe.py`: read the full session-start context before/after and confirm `__list_apps__` no longer dominates while every app remains reachable via `open_app`.

## Builder notes
Fixed in `core/app/list_apps.py` (presentation only; VISION.md:13 /
COORDINATION.md rule 2 exception for frozen-core bloat):

- Added `_CATALOG_MAX_APPS = 24`; `generate_interface()` now renders at most
  24 app lines (each still a parseable `{open_app:"<id>"}` form) and a single
  `(+N more — execute list_apps for the full catalog)` marker instead of the
  unbounded list. The always-open, budget-exempt `__list_apps__` tab no longer
  scales linearly with installs; no change to discovery of the shown apps.
- `execute()` keeps `app_count` and now also returns the full `apps` id list,
  so a human/agent can observe the rest on demand via the simulator.

Observed with 74 installed apps: catalog interface dropped from 9,271 to
2,998 chars (26 lines: header + 24 app lines + `(+50 more …)`), with 25
`{open_app:...}` forms and `execute` returning `app_count=74`, `apps_len=74`
(first `app_000`, last `app_073`). `python3 tests/sim_observe.py` exit 0 —
READ the full output: `### session start`, `### catalog:` (all 74 ids still
listed there by the observe script), `### open/execute` success, `tab_in_context=True`,
`OBSERVE SESSION COMPLETE`, no tracebacks.
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
failures vs baseline. Committed as `fix: 200-list-apps-catalog-unbounded-per-turn-bloat`.

