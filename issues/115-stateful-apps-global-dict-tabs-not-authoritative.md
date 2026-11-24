# [P1] Stateful apps keep canonical state in process-global dicts; tabs are a non-authoritative echo

- Status: done
- Area: vision
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `apps/source_notebook/handler.py:21-31,309-343` (`_LEDGERS`, echo to tab only under `if tab_label`), with the explicit comment at `:21-26` that stored tab params are NOT fed back into `execute()`
  - `apps/query_planner/handler.py:20-30`, `apps/evidence_matrix/handler.py:21-31`, `apps/answer_draft/handler.py:27-38`, `apps/claim_extract/handler.py:31-39`, `apps/recipe_book/handler.py:35-53`, `apps/data_join/handler.py:38-57` (same per-agent dict pattern; two are byte-identical bounded ledgers)
  - `core/agent/runner.py:724` and `sim_agent_service/simulator.py:472` — handler `action` built from the command only; persisted tab `params` (`core/app/app_manager.py:539-555,790-806`) are never fed back into `execute()`

## Problem

The source states the anti-pattern outright:

```
# stored tab params are NOT fed back into execute(); they are only rendered by
# generate_interface(). Keep the canonical ledger here, keyed by agent_id, and
# echo it to _update_tabs so the human/agent can observe it in the tab.
_LEDGERS: dict[str, dict] = {}
```

Observed through the simulator stack: open a labeled `source_notebook` tab, `add url=https://example.org/a` → tab shows `Sources: 1`; wipe the in-memory `_LEDGERS` (equivalent to a process restart; DB/tabs untouched) → tab **still** shows `Sources: 1` from the persisted echo, but a benign `execute {"op":"list"}` returns `total: 0` and overwrites the tab echo to `Sources: 0`. The state a human observes is not what execute operates on; a restart silently resets all seven apps; and `agent_id`-keyed apps don't scope state per tab (two tabs of the same app share one store). The same seven apps also reimplement the bounded/unbounded per-agent dict, so any fix belongs in one place.

## Why it matters (vision link)

VISION.md:3-4 "An agent's whole world is its open tabs; every turn the world is rebuilt from `generate_interface()`"; `agent.md:21` "State is tabs, not transcript … render live state in `generate_interface()`." Here the tab is a decorative mirror of a process-global dict — the exact opposite. Also breaks VISION.md:22-23 observability: a human in the simulator sees state that the next execute silently discards.

## Suggested fix

Prefer an app-shaped fix: make each stateful app round-trip its state through an explicit state param so the tab row is the single source of truth — the pattern `apps/stage_digest` and the `*_state`/`sets_state` handlers already sketch (echo state into every execute action, read it back from params, never from a module global). A shared `apps/_lib/` bounded-store helper would only cement the anti-pattern and is **not** the right fix here. A truly clean fix (`ctx.get_tab_state(tab_label)` on `AppHandlerContext`) needs a small core addition; if that route is chosen, say so explicitly as core-unavoidable. Verify via `python main.py -s` / `tests/sim_observe.py`: add a source, simulate a fresh process (clear handler globals but keep DB), confirm the tab and the next execute agree.

## Builder notes

Fixed the two apps from the issue's path list that still exist on this branch
(`apps/recipe_book/handler.py`, `apps/data_join/handler.py`); the other five
named apps were removed/renamed by later SPEC merges, and their surviving
successors (answer, claim_audit, evidence_synth, source_dedup, …) were already
converted to tab-authoritative state by earlier runs referencing #115.

Chose the extension-only fix (no core/sim/_lib edits): each handler now reads
its canonical state back from its own labeled tab's persisted params via the
injected context's authoritative `ctx.list_open_tabs()` accessor, and treats
the process-global `_LEDGERS` dict only as a cache for tab-less/offline calls.
String-encoded state params are parsed defensively; a tab that never echoed
state reads as EMPTY rather than inheriting another tab's global state. The
existing `_update_tabs` echo keeps the tab row as the single source of truth.

Observed via `python3 tests/sim_observe.py` (new `#115` section): after saving
a recipe / loading a row-set into an open labeled tab, wiping the module
`_LEDGERS` (process-restart equivalent, DB/tabs untouched) still yields
`recipe_count=1` and `row_count=2` on the next execute, while a second labeled
tab of the same app stays empty (`recipe_count=0`; `Unknown set: a`). Before
the fix the same sequence reset to `0` / crashed with `Unknown set`.

Verification: `python3 tests/sim_observe.py` exits 0;
`python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
= 21 passed (no new failures); recipe_book + data_join app smokes = 6 passed.
Commit: `fix: 115 tab-authoritative state for stateful apps` on build/test.

