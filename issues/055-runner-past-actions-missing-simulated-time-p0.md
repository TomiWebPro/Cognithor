# [P0] AgentRunner records past actions without `time_svc`, dropping simulated `bot_timestamp` and drifting from simulator

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `core/agent/runner.py:141-143,316-319,497-501,514-517,528-532,547-552,556-561,567-571,576-580,584-588,591-595`
  - `core/past_action/past_actions.py:56-79`
  - `sim_agent_service/simulator.py:400-410,418-424,430-473,511-519,...` (passes `time_svc=time_svc` on past-action recording)

## Problem
`PastActionsService.record_action` stores `bot_timestamp = time_svc.now().isoformat() if time_svc else None` (`core/past_action/past_actions.py:56-79`), which is how past actions align with the agent's simulated clock. The simulator consistently passes `time_svc` when recording user/assistant actions, but production `AgentRunner` records actions without `time_svc`, so runner-originated actions lose simulated timestamps.

Concrete refs in `core/agent/runner.py` (no `time_svc=` passed):
- `141-143`: final assistant response `record_action(agent_id, "assistant", response)`
- `316-319`: `list_diary` result `record_action(agent_id, "assistant", json.dumps(result))`
- `497-501`, `514-517`, `528-532`: execute-path errors/results in `_do_execute`
- `547-552`, `556-561`: `_do_open_app` success/error
- `567-571`, `576-580`, `584-588`, `591-595`: `_do_close_tab` error/success/error paths

By contrast, simulator dispatch records with `time_svc=time_svc` (e.g. `sim_agent_service/simulator.py:400-410,418-424,430-473,511-519`), so the same logical actions produce different stored timing metadata depending on runner vs simulator.

## Why it matters (vision link)
VISION.md states "Agent-own simulated time (`core/time/time_service.py`: real-epoch → agent-epoch × ratio)..." and treats time as cognition; VISION.md also lists "Drift: simulator vs production `AgentRunner` accepting different things" and `agent.md` makes simulator/runner parity the contract. Missing `bot_timestamp` on runner-recorded actions breaks time-consistent observability and makes production behavior diverge from what a human observes in the simulator.

## Suggested fix
One-session, core-local parity fix (unavoidable because recording happens in runner; keep behavior aligned with existing `record_action` API):
1. In `AgentRunner`, pass `time_svc=self.time_svc` to every `self.past_actions_svc.record_action(...)` call (including final response, notes/diary command results that record actions, execute/open/close success and error paths).
2. Audit for any remaining runner-side `record_action` calls without `time_svc` and add a quick grep-based check in the fix notes.
3. (Inventive) While touching this, also record a compact `app_id`/`summary` consistently for non-execute command results where helpful (e.g. open/close/list_diary/config-equivalent outcomes) so past-actions stay lean and scannable without changing semantics.
4. Verify via simulator path and a scripted runner-style observation that newly recorded actions include `bot_timestamp` when `time_svc` is present.

## Builder notes
- Fixed `core/agent/runner.py`: every `PastActionsService.record_action(...)` call in the runner now passes `time_svc=self.time_svc` (final response, list_diary, execute denied/no-handler/success, open_app success/error, close_tab missing/not-found/success/error).
- Added compact summaries/app context on runner-recorded actions for leaner past-actions scanning: `response`, `list_diary` (`app_id=__diary__`), `execute_denied`, `execute_no_handler`, `open_app`/`open_app_error`, `close_tab`/`close_tab_error` (execute success keeps handler-provided summary).
- Audit: `grep -n "record_action" core/agent/runner.py` shows all 11 call sites include `time_svc=self.time_svc`.
- Observed: ran `python3 tests/sim_observe.py` (completed; session exercised open/execute/context/close across apps including new/changed-surface-adjacent behavior; no regressions observed in output). Scripted runner-style observation (temp `SecureDbService` + `AgentRunner` with `time_svc` mock) calling `_do_open_app` and `_do_close_tab` recorded actions `[('open_app', '2099-01-02T03:04:05+00:00'), ('close_tab', '2099-01-02T03:04:05+00:00')]` with `bot_timestamp` present.
- No commit created. No queue item taken (worked oldest open P0 issue). Not a new/changed app handler, so no additional `tests/sim_observe.py` transcript cases added.
