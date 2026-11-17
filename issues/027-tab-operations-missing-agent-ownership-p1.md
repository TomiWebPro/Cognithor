# [P1] Tab mutation APIs do not enforce agent ownership of `tab_id`

- Status: done
- Area: security
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `core/app/app_manager.py:313-322` (`close_tab`)
  - `core/app/app_manager.py:406-421` (`refresh_interface`)
  - `core/app/app_manager.py:497-507` (`update_tab_params`)
  - `core/app/app_manager.py:472-478` (`set_tab_persistence`)
  - `core/agent/runner.py:512-521` (`_do_close_tab` passes only `tab_id`)
  - `sim_agent_service/simulator.py:196-208` (`_handle_close`)

## Problem
Several `AppTabManager` operations mutate or read/write tab state by `tab_id` without verifying that the tab belongs to the acting `agent_id`:

```python
def close_tab(self, tab_id: str) -> bool:
    existing = self._svc.query_one(
        "SELECT id, is_persistent FROM agent_open_apps WHERE id = ?", (tab_id,)
    )
    ...
    self._svc.execute("DELETE FROM agent_open_apps WHERE id = ?", (tab_id,))
    return True
```

`update_tab_params`, `refresh_interface`, and `set_tab_persistence` similarly query/update by `id` only. Callers like `AgentRunner._do_close_tab` and simulator close handling know the current `agent_id` but do not (and currently cannot, via API shape) enforce ownership. In multi-agent deployments or if a tab id is leaked/guessed/mistyped, one agent/session can close or alter another agent's tabs, breaking state isolation.

## Why it matters (vision link)
`VISION.md` calls out "Safe by default..." and security as a top audit lens. Tabs are the agent's whole world/state; unauthorized cross-agent mutation is a security and correctness break even if today’s common usage is single-agent.

## Suggested fix
Add ownership-aware APIs or optional `agent_id` scoping (e.g. `close_tab(tab_id, agent_id=None)` / internal check that `agent_id` matches, and `WHERE id=? AND agent_id=?` when provided) and update runner/simulator/app-internal callers to pass the acting agent id for user-driven operations. Return/raise a clear "not found/not owned" result without mutating foreign tabs. Keep system/internal maintenance paths explicit if they must bypass scoping. Verify via an observed session that an agent cannot affect another agent's tab by id.

## Builder notes
Fixed in core (unavoidable): tab ownership is enforced solely by `AppTabManager` in
`core/app/app_manager.py` — the single authority for tab state; apps never own tab
mutation, so no app-shaped fix exists. Added optional `agent_id=None` scoping to
`close_tab`, `get_open_app`, `refresh_interface`, `set_tab_persistence` and
`update_tab_params` (queries/deletes/updates use `WHERE id=? AND agent_id=?` when
provided; `update_tab_params` no-ops on an unowned id). Updated all user-driven
callers to pass the acting agent id: `AgentRunner._do_close_tab` (model-controlled
close), note edit/reset/delete tab calls, simulator `_handle_close` + note-delete
close, the tabs-persist API router and the interactive CLI (scoped to the record's
agent). Internal `app_manager` maintenance paths also pass `agent_id` where in scope;
truly global paths keep the legacy unscoped form. Behavior is backward-compatible
(no `agent_id` = old behavior).

Verified by observation (read, not asserted):
- `python3 tests/sim_observe.py` — exit 0, all manifests OK, `close tab -> closed`,
  session completed with no exceptions.
- Focused two-agent observation: B's close/refresh/param/persistence attempts on
  A's tab all fail ("not found"/False/None/no change) and A's tab survives; A's own
  close succeeds; `get_open_app(tid, agent_id=B)` returns None.

Commit: `fix: #027 scope tab mutations to owning agent_id`.

