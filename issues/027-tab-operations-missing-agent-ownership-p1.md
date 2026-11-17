# [P1] Tab mutation APIs do not enforce agent ownership of `tab_id`

- Status: open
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
(leave empty; builder fills in what it did + commit)
