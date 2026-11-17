# [P1] `open_app` paths bypass per-agent install/enable gating

- Status: done
- Area: security
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `core/app/app_manager.py:224-268` (`AppTabManager.open_app` checks registry existence for non-system apps but never checks `agent_app_mgr` install/enable)
  - `core/app/app_manager.py:446-461` (`process_tab_operations` opens `_open_tabs` via `open_app` with no gating)
  - `core/agent/runner.py:507-527` (`_do_open_app` opens directly; compare execute path `runner.py:480-490` which enforces install/enable)
  - `sim_agent_service/simulator.py:172-193,385-402` (`_handle_open` and open command dispatch open directly; compare execute path `simulator.py:444-462`)
  - `agent.md` (per-agent install/enable/config)

## Problem
Non-system apps are intended to be controlled per agent (install/enable/config). `AgentRunner._do_execute` and simulator execute correctly reject uninstalled/disabled apps (`agent_app_mgr.get_agent_app(...).is_enabled`). However, opening an app tab is not gated:

```python
# core/app/app_manager.py:224-268
def open_app(...):
    ...
    if is_system:
        app_record = None
    else:
        app_record = self._app_registry.get_app(app_id)
        if app_record is None:
            raise ValueError(f"App '{app_id}' not found in registry")
    # no agent_app_mgr install/enable check
    tab_id = self._ensure_unique_tab_id()
    ...
```

Both production (`runner.py:507-527`) and simulator (`simulator.py:172-193,385-402`) open tabs through this path, and app-emitted `_open_tabs` in `process_tab_operations` do as well. An agent can therefore open (and keep live interface state for) apps that are not installed/enabled for it, bypassing per-agent app policy.

## Why it matters (vision link)
`VISION.md`/`agent.md` require safe, controlled growth via per-agent app install/enable/config. Bypassing that control weakens isolation and lets agent behavior depend on apps outside its allowed set, undermining "safe by default" and predictable app composition even if execution is separately gated.

## Suggested fix
Centralize install/enable enforcement for non-system `open_app` operations in `AppTabManager` (or a shared helper used by all callers), taking `agent_id` into account:
1. In `open_app`, when `not app_id.startswith("__")` and `agent_app_mgr` is available, require an enabled agent-app record before creating the tab; raise a clear error (and do not insert a row) when not installed/disabled.
2. Ensure `process_tab_operations` `_open_tabs` benefits from the same check (so apps cannot cause unauthorized tabs to open) and that runner/simulator surface the failure consistently (error result / logged warning as appropriate for their path).
3. Preserve existing behavior for system apps and for contexts without `agent_app_mgr` only if explicitly intended; prefer failing closed for per-agent contexts.
4. Manually observe in `python main.py -s` that `open` for an uninstalled/disabled app is rejected in the same spirit as `execute`, and that installed/enabled apps still open normally.

## Builder notes
Fixed in `core/app/app_manager.py` (core change unavoidable: the bypass is in
`AppTabManager.open_app` itself, the single choke point shared by runner,
simulator and app-emitted `_open_tabs`; no app-shaped fix possible).

- `open_app`: for non-system apps, when `agent_app_mgr` is present, require an
  installed + enabled `AgentApp` record before inserting a tab row; raise a
  clear `ValueError` otherwise (system `__*` apps and contexts without a
  manager keep prior behavior).
- `process_tab_operations`: wrap app-emitted `_open_tabs` in `try/except
  ValueError` so an unauthorized tab request is logged and skipped instead of
  aborting the turn. Runner `_do_open_app` and simulator `_handle_open` already
  catch `ValueError` and surface it as an error result / past action, so both
  harnesses stay consistent with no further edits.

Verification (observe, don't assert): `python3 tests/sim_observe.py` (exit 0,
524 lines) — all installed apps still open (`open=opened`), fired `cron_job`/
`reminder` tabs and system tabs intact, no regressions. Direct dispatch
observation: uninstalled app -> `{'error': "App 'sqlite_query' is not installed
..."}`, after install -> `status: opened`, after disable -> `{'error': "... is
disabled ..."}`, execute path still gated.

Commit: `fix: #034 gate open_app by per-agent install/enable`.
