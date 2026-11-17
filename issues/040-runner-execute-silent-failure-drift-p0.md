# [P0] Runner execute/open flows silently drop failures, drifting from simulator observability

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `core/agent/runner.py:438-505` (`_handle_app_commands`, `_do_execute`)
  - `core/agent/runner.py:507-535` (`_do_open_app`, `_do_close_tab`)
  - `sim_agent_service/simulator.py:444-520` (execute/open/close dispatch branches)

## Problem
Production `AgentRunner` and simulator `_dispatch` produce different observable outcomes for common app-command failures:

1. **Missing handler on execute**
   - Runner: if no handler is registered it logs and returns with no assistant past action, no result/error fed back into the turn.
     ```python
     handler = self.app_tab_mgr._handlers.get(app_id)
     if handler is None:
         logger.warning("No handler for app '%s'", app_id)
         return
     ```
     (`core/agent/runner.py:495-499`)
   - Simulator: returns an explicit error result, records an assistant past action with the error, then appends updated context.
     (`sim_agent_service/simulator.py:472-487`)

2. **Execute blocked because app is not installed/enabled**
   - Runner: logs warning and returns silently (no recorded error/result).
     (`core/agent/runner.py:488-492`)
   - Simulator: emits error payload, records assistant past action, appends context.
     (`sim_agent_service/simulator.py:451-466`)

3. **Open/close failures**
   - Runner `_do_open_app` catches `ValueError` and only logs a warning; on success it records an `"opened"` past action but never exposes the error/success as a structured command result in response-visible flow. `_do_close_tab` similarly logs failures and (even on success) records no assistant past action.
     (`core/agent/runner.py:507-535`)
   - Simulator records/returns structured success or error results for open/close and appends context consistently.
     (`sim_agent_service/simulator.py:385-442`)

These paths mean a human stepping through the simulator can see failures and resulting state transitions that a production-run agent turn will not persist/observe in the same way.

## Why it matters (vision link)
`VISION.md` requires "Every app human-drivable through the simulator..." and `agent.md` Testing/binding rule states: "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts, and both must funnel through `AppTabManager.process_tab_operations`. Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug."

## Suggested fix
Unify failure/success side effects for app tab commands in production with simulator semantics (one session, core-only behavior alignment):
1. In `_do_execute`, when an app is uninstalled/disabled or handler is missing, record an assistant past action containing the error (app_id-scoped, compact summary) instead of silently returning; keep logging. Do not claim execution occurred.
2. In `_do_open_app`/`_do_close_tab`, ensure both success and failure produce consistent assistant past-action records (and compact summaries) matching simulator-observable outcomes (opened/closed vs error), while preserving existing behavior of not inventing tab state on failure.
3. Keep `process_tab_operations` usage and command parsing behavior unchanged except for making outcomes observable; avoid core redesign. If a shared helper reduces duplication between runner/simulator for result/error recording, prefer that only if it stays within the touched command-handling code and does not broaden scope.
4. Verify manually via `python main.py -s` and a production-path run trace that missing handler, disabled app execute, and invalid open/close now leave comparable observable traces/state.

## Builder notes
- `core/agent/runner.py`: `_do_execute` now records assistant past actions (app-scoped, JSON error payload) instead of silently returning when execute is blocked because app is uninstalled/disabled (`{"error":"App '...' is not installed or not enabled for this agent"}`) or when no handler is registered (`{"error":"No handler registered for app: ..."}`); logging preserved, no handler execution/process_tab_operations on these paths.
- `_do_open_app`: records assistant past-action error `{"error": str(e)}` (with app_id when available) on `ValueError` failures; success path unchanged in observable PA shape (`tab_id/app_id/status opened`).
- `_do_close_tab`: records assistant past actions for all outcomes — success `{"tab_id":..., "status":"closed"}` when `close_tab` returns true, not-found `{"error":"Tab '...' not found"}` when false, missing `tab_id` `{"error":"tab_id required"}`, and `ValueError` `{"error": str(e)}`; preserves not inventing tab state.
- Observed: `python3 tests/sim_observe.py` completed successfully (full scripted session). Targeted production-path observe via `AgentRunner._handle_app_commands` on temp services recorded assistant past actions in order: missing-handler execute -> `{"error":"No handler registered for app: no_such_app"}` (app_id no_such_app), disabled/not-installed execute -> `{"error":"App 'read_from_file' is not installed or not enabled for this agent"}` (app_id read_from_file), open failure -> `{"error":"App 'no_such_app' not found in registry"}`, close without tab_id -> `{"error":"tab_id required"}`, close not-found -> `{"error":"Tab 'zzzzzz' not found"}`, successful open -> `{"tab_id":"...","app_id":"list_directory","status":"opened"}`, successful close -> `{"tab_id":"...","status":"closed"}`.
- No queue item taken (open P0 issue existed). No commit created in this run. No new/changed app requiring `python main.py -s` open/execute/context drive for an app.
