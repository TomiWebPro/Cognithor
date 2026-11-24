# [P2] A third disjoint set of ~14 apps still reads its own tab state via private core `_svc` raw SQL (follow-up to #143/#163)

- Status: done
- Area: vision
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - Representative: `apps/claim_audit/handler.py:111-128` (`SELECT app_id, tab_label, params FROM agent_open_apps ...` at `:125`)
  - Same pattern: `apps/change_brief/handler.py:597`, `apps/evidence_synth/handler.py:128`, `apps/temporal_audit/handler.py:619`, `apps/generality_audit/handler.py:681`, `apps/source_dedup/handler.py:634`, `apps/diagnose/handler.py:175`, `apps/research_loop/handler.py:170`, `apps/answer/handler.py:831`, `apps/query_reformer/handler.py:475`, `apps/source_appraisal/handler.py:553`, `apps/launch_decision/handler.py:763`, `apps/toolchain_probe/handler.py:465`, `apps/data_profile/handler.py:199`
  - Sanctioned accessor: `core/app/app_manager.py:219-246` (`AppHandlerContext.list_open_tabs`, wired into every handler at `:471-473`)
  - `apps_service/database.py:319-322` (`AgentAppManager` exposes only `_svc`; **no** `list_open_apps` method, so the "public" branch in these apps is dead)

## Problem
These handlers try a public `mgr.list_open_apps(agent_id)` lookup that cannot
exist on the injected `AgentAppManager`, then always fall through to private
`ctx._agent_app_mgr._svc.query(...)` with hardcoded SQL against the frozen
core `agent_open_apps` table:

```python
# apps/claim_audit/handler.py:113-128
mgr = getattr(ctx, "_agent_app_mgr", None)
rows = None
finder = getattr(mgr, "list_open_apps", None)   # does NOT exist on AgentAppManager
if callable(finder):
    ...
if rows is None:                                # always taken
    query = getattr(getattr(mgr, "_svc", None), "query", None)
    rows = query("SELECT app_id, tab_label, params FROM agent_open_apps "
                 "WHERE agent_id = ? ORDER BY opened_at LIMIT ?", (agent_id, 40))
```

This is the same anti-pattern #143 and #163 catalogued, but none of the 30
apps named there appear in this set. The sanctioned
`ctx.list_open_tabs(agent_id, max_tabs=...)` is already injected and is used by
sibling apps (e.g. `run_control:626`, `run_compose:753`); these apps simply
never call it.

A concrete correctness bug proves the raw-SQL path is not harmless:
`apps/launch_decision/handler.py:763` selects only `tab_label, params` but
filters on `app_id` at `:777`, so `_field(rec, "app_id")` always reads the
default and **every row is skipped** — that app's own-state read can never
succeed. `toolchain_probe` and `data_profile` keep the private fallback even
though they do have a `ctx.list_open_tabs()` primary path.

## Why it matters (vision link)
VISION.md:3-4 says "An agent's whole world is its open tabs; every turn the
world is rebuilt from `generate_interface()`", and `agent.md` rule 6 requires
extension-only growth with no frozen-core internals. When an app bypasses
tab state for private core SQL, a human in the simulator (which seeds and
inspects tabs via `AppHandlerContext`) cannot reproduce or observe what the
app actually read, breaking VISION.md:22-23's "a human must always be able to
step into the agent's shoes". The #163 builder notes explicitly stopped at
that run's three live carriers and called its set disjoint — this is the next
disjoint set.

## Suggested fix
In each listed app, replace the `_svc.query("SELECT ... FROM agent_open_apps")`
block with `ctx.list_open_tabs(agent_id, max_tabs=<existing cap>)` and drop the
dead `mgr.list_open_apps` / `_svc.query` fallbacks. For `launch_decision`, also
stop filtering on a column the query no longer selects. Observe each changed
app through `tests/sim_observe.py` (open → execute → READ context) with seeded
tab state so the human can see the same data the handler used. This is an
apps-only change — no `core/` edit, no new `_lib` helper required.

## Builder notes
Fixed on `build/test` in one commit (`fix: 196-own-tab-state-via-context-accessor`).

All 14 apps in this issue's disjoint set were migrated off the dead
`mgr.list_open_apps` probe and the private
`ctx._agent_app_mgr._svc.query("SELECT ... FROM agent_open_apps")` fallback to a
single `ctx.list_open_tabs(agent_id, max_tabs=...)` call inside try/except:
`claim_audit`, `change_brief`, `evidence_synth`, `temporal_audit`,
`generality_audit`, `source_dedup`, `diagnose`, `research_loop`, `answer`,
`query_reformer`, `source_appraisal`, `launch_decision`, `toolchain_probe`,
`data_profile`. Result shapes are preserved (same dict fields; params still
JSON-decoded where they were; `_row_get`/`_normalise_tab` projections kept).

`launch_decision` also gets its concrete correctness fix: the old raw query
selected only `tab_label, params` yet filtered on `app_id`, so
`_field(rec, "app_id")` always saw the default and every row was skipped.
`list_open_tabs` returns `app_id`, so the filter now matches real state.
`toolchain_probe` and `data_profile` lose their now-dead private fallbacks
while keeping the context accessor as the sole path.

Apps-only change: no `core/`, `sim_agent_service/`, `apps/_lib/`,
`api_service/`, `endpoint/`, `README.md`, `BATCH-QUEUE.md` or `queues/` edits;
no new `_lib` helper needed (the sanctioned accessor already landed in #163).

Verification: `python3 -m py_compile` on all 14 handlers passed;
`python3 tests/sim_observe.py` exit 0 with `OBSERVE SESSION COMPLETE`
(1440 lines, same count and summary shape as the clean-tree baseline — diff
was only timestamps/random ids/passwords); `python3 -m pytest
tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` →
21 passed, no new failures (baseline 21 passed).

Sync note: `git fetch origin && git merge origin/main` was a no-op because
`origin/main` is a stale June-2026 GitHub ref with no `issues/` directory; the
open issues live on local `main` (the integration branch the production fix
job merges). I fast-forwarded `build/test` from local `main` (fast-forward,
no conflicts) to pick up issues 168–196 before taking this one.

