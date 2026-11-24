# [P1] Simulator never renders triggered/ringing alarms into context — time-cognition event is invisible

- Status: done
- Area: vision
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `core/agent/runner.py:57-93` — production collects `check_alarms()` + `get_triggered_alarms()` and prepends `[Alarm Ringing!] …` to the LLM context
  - `sim_agent_service/simulator.py:318-362` (`_dispatch`) and `:343-358` (`_ctx`) — no alarm check, no ringing banner in any emitted context
  - `core/time/time_handler.py:76-83` — `__time__` tab lists only `get_pending_alarms()` (`triggered = 0`, `alarm_service.py:128-132`), so a fired alarm disappears from the tab too
  - `core/time/alarm_service.py:78-110` — `check_alarms` / `get_triggered_alarms`

## Problem

Production `AgentRunner.run()` injects a `[Alarm Ringing!]` block with the message and an acknowledge affordance (`runner.py:67-93`). The simulator's context path does not: it never calls `check_alarms`/`get_triggered_alarms` and emits no banner. Observed: set an alarm 2 s out with message `WAKE UP NOW`, wait, then `check_alarms(agent_id)` returns `['WAKE UP NOW']` (it fired), but the simulator `context` result contains no `[Alarm Ringing!]`; the message appears only in the past-action echo of what the human typed, and the `__time__` tab's "Pending Alarms" list no longer contains it. The alarm vanishes from all observable state at the moment it matters. Distinct from open #076/#082/#094/#102, which concern the runner's banner repetition/save-order/message handling, not the simulator's total omission.

## Why it matters (vision link)

`agent.md:24` "Alarms + 1s `AlarmScheduler` wake agents; `[Alarm Ringing!]` prepends context. Time is cognition here."; VISION.md:22-23 "a human must always be able to step into the agent's shoes"; `agent.md:39-43` "The simulator is the contract." The central simulated-time event is unobservable in the contract tool.

## Suggested fix

Make the simulator's context path mirror production: have `_ctx()` (or a shared helper used by both) call `alarm_svc.check_alarms`/`get_triggered_alarms` and prepend the same `[Alarm Ringing!]` block to the context it returns. Put the banner builder in one shared place (e.g. `core/time/alarm_service.py`) so the two paths cannot drift; note `runner.py:89-90` currently saves context *before* prepending the banner (tracked by #082) — keep that ordering decision consistent. Prefer surfacing as context rather than a new tab. Verify via `python main.py -s`: fire an alarm and confirm the next `context` panel shows the banner with the message and acknowledge affordance.

## Builder notes
Fixed in this run (commit `fix: 116 surface fired alarms in simulator context`). Moved the `[Alarm Ringing!]` / "awaiting acknowledgement" banner construction into one shared helper, `core/time/alarm_service.py:build_alarm_notification()` + `collect_alarm_notification()`, which fires due alarms via `check_alarms()` and builds the bounded reminder from `get_triggered_alarms()` (#076 semantics preserved). Production `AgentRunner.run()` now calls the shared helper (was an inline duplicate). The simulator context path (`sim_agent_service/simulator.py`: `_context`, `_dispatch._ctx`, `_handle_input` and the initial session panel) now prepends the same notification and saves it into the agent's last_context before returning, so the human/agent sees fired alarms in `context` and the saved snapshot matches (#082 ordering kept). No new tab; surfaced via context as suggested. Verified: `python3 tests/sim_observe.py` exits 0 and its new #116 observation shows banner=True msg=True ack=True saved_banner=True; `pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` = 21 passed (no new failures). core/ + sim_agent_service/ edits were made only together with flipping this issue to done in the same run.

