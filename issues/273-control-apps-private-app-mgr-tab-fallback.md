# [P2] `run_control` / `run_compose` fall back to a nonexistent private core manager for tab state

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `apps/run_control/handler.py:101-115` (`_live_tabs`, fallback at :108)
  - `apps/run_compose/handler.py:175-185` (`_live_tabs`, fallback at :182)
  - `core/app/app_manager.py:240-247` (`AppHandlerContext.list_open_tabs`, the sanctioned accessor)
  - `core/app/app_manager.py:772` (`AppTabManager.list_open_apps` — the only owner of that method)
  - `apps_service/database.py:319` (`AgentAppManager` has no `list_open_apps`)

## Problem

The only two live handlers that still reach into a private core manager for tab
state do so as a silent fallback. Both `_live_tabs` helpers first call the
sanctioned `ctx.list_open_tabs(...)`, but on any exception fall back to
`ctx._agent_app_mgr.list_open_apps(...)`:

```python
# apps/run_control/handler.py:101-111 (run_compose:175-183 is the same shape)
def _live_tabs(ctx, agent_id: str, limit: int = 40) -> list:
    if not agent_id or ctx is None:
        return []
    try:
        raw = ctx.list_open_tabs(agent_id, max_tabs=limit) or []
    except Exception:
        try:
            raw = ctx._agent_app_mgr.list_open_apps(agent_id) or []
        except Exception:
            raw = []
```

That fallback is currently dead: `AgentAppManager` has no `list_open_apps`
(only `AppTabManager` does, at `core/app/app_manager.py:772`), so the inner
`AttributeError` is swallowed and the apps silently render an empty tab list.
The failure is invisible to a human rehearsing in the simulator: a transient
`list_open_tabs` error produces "no tabs" with no signal, instead of a bounded,
observable result. The private-manager path also returns raw
`AgentOpenAppRecord` objects rather than the plain bounded dicts the sanctioned
accessor provides, so if the method is ever added the two branches would render
different data — a latent simulator/production divergence.

## Why it matters (vision link)

VISION.md:10-15 ("The one rule": growth is extension-only; core frozen) and
agent.md:25 (apps import only `AppHandler` + `apps._lib.*`) — an app reaching
into `ctx._agent_app_mgr` pulls core state access into app logic. VISION.md:35
and :22-23 — anything a human cannot observe through the simulator is a vision
break; a swallowed `except` that silently empties the visible world is exactly
that. Done #143/#163/#196 migrated the raw-SQL carriers but did not list these
two apps; their builder notes cite `_live_tabs` call sites as examples of the
*correct* pattern without auditing the fallback inside it.

## Suggested fix

Delete the `try/except` fallbacks in both `_live_tabs` helpers so they use only
`ctx.list_open_tabs(agent_id, max_tabs=limit)` (the clean pattern already used
in `toolchain_probe:451`, `data_profile:178`, `edit_plan:138`,
`regression_proof:273`). If resilience is desired, narrow the exception to log
a bounded, human-visible error rather than silently returning `[]`. No core
changes — this is an app-local cleanup. Confirm with a simulator observation of
`run_control` and `run_compose` that live tabs still render, then force a
`list_open_tabs` fault (test harness) and verify the failure is observable.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

