# [P0] Plain-input simulator rehearsal collects ringing alarms twice, downgrading the full banner to a compact reminder

- Status: done
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `sim_agent_service/simulator.py:404` — `_dispatch` calls `collect_alarm_notification` once per dispatch and passes that banner to `_ctx()` (`:415`)
  - `sim_agent_service/simulator.py:487-489` — a command-less item (`{"input": ...}` / `command == ""`) is routed to `_handle_input`
  - `sim_agent_service/simulator.py:296-305` — `_handle_input` calls `collect_alarm_notification` a **second** time and passes that result to `_context`
  - `sim_agent_service/simulator.py:202-205` — that weaker result is what gets prepended and saved as `agent.last_context`
  - `core/agent/runner.py:117,127-131` — production collects once and prepends/saves the full banner
  - `core/time/alarm_service.py:51-67` — collector is stateful; `:61` calls `check_alarms`
  - `core/time/alarm_service.py:126-147` — `check_alarms` sets `triggered = 1` on every due alarm (`:136-139`)
  - `core/time/alarm_service.py:32-47` — full multi-line banner branch vs. one-line "awaiting acknowledgement" reminder branch

## Problem
The alarm collector fires (and consumes) due alarms, but the simulator's plain-input path calls it twice in one turn:

```python
# sim_agent_service/simulator.py:404 — first call, full banner
alarm_notification = collect_alarm_notification(alarm_svc, agent_id)

# sim_agent_service/simulator.py:487-488 — plain input goes through _handle_input
if not command:
    handler_result = _handle_input(json.dumps(item), services, agent_id, agent=agent)

# sim_agent_service/simulator.py:298-305 — second call inside _handle_input
alarm_notification = collect_alarm_notification(services.get("alarm_svc"), agent_id)
ctx = _context(..., alarm_notification=alarm_notification, ...)
```

`check_alarms()` marks each fired alarm `triggered = 1` (`alarm_service.py:136-139`), so the second call finds the same alarms only in `get_triggered_alarms()`. `build_alarm_notification()` therefore takes the `previous` branch (`:40-47`) and returns `[Alarms awaiting acknowledgement: <id>] — acknowledge with {...}`, while the full `[Alarm Ringing!]` banner with the message and copyable acknowledge hint (`:32-39`) from the first call is discarded on this path. The banner shown in `handler_result["context"]` and the text saved at `:202-205` are both the weakened one.

Production does not do this: `AgentRunner.run()` collects exactly once (`runner.py:117`), prepends that result to the prompt and persists the same text (`:127-131`). A human rehearsing plain input therefore sees a bare ID reminder where the production agent receives the alarm message, and the saved context snapshot diverges from production's. This is a regression in the #116 fix: that issue moved banner construction into a shared helper and added the single-collection comment at `:401-404`, but did not remove the older call in `_handle_input`. #076 (repeat-banner spam), #081/#082 (saved context) and #116 (initial surfacing) do not cover the double collection.

## Why it matters (vision link)
agent.md:38-42 is binding: "`_dispatch` must always accept exactly what production `AgentRunner` accepts … Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." VISION.md:22-23 requires that a human can step into the agent's shoes via the simulator; VISION.md:32 lists "Drift: simulator vs production `AgentRunner` accepting different things" as a first-class audit lens. Here the human cannot see or rehearse the alarm the model actually gets.

## Suggested fix
Make alarm collection once-per-turn on both paths: add an optional `alarm_notification: str = ""` parameter to `_handle_input` (`simulator.py:279-284`), delete the second `collect_alarm_notification` call at `:298`, and pass the value already collected at `:404` from the `:488` call site. Keep `_context`'s `alarm_notification=` wiring unchanged so the shared builder remains the single source of truth. `_handle_input` currently has only that one caller, so no other path needs a collector; if a new caller is added later it must collect once and pass the result in. No core edit needed — the duplication is simulator-only. Verify by observation in `python -m cli_service.server -s`: set an alarm, advance the clock past it, submit a plain input item, and read the rebuilt context plus saved context — the full `[Alarm Ringing!]` message must appear exactly once, with the acknowledge affordance, and no `[Alarms awaiting acknowledgement: …]` line for the same alarm.

## Builder notes
Fixed on `build/test` (simulator-only; gate-owned `apps/_lib/` and frozen
`core/`, `api_service/`, `endpoint/` untouched). Added an optional
`alarm_notification` parameter to `_handle_input` and pass through the single
banner already collected in `_dispatch`; removed the second
`collect_alarm_notification` call that consumed the fired alarms and made the
shared builder emit (and save) a compact ``Alarms awaiting acknowledgement``
reminder instead of the full `[Alarm Ringing!]` banner. Added a #207 observation
block to `tests/sim_observe.py`: with an alarm armed past the simulated clock,
a command-less `{"input": "hello"}` rehearsal now shows `banner=True msg=True
reminder=False` in both the emitted context and the saved snapshot (before the
fix both were `banner=False msg=False reminder=True`). Verification:
`python3 tests/sim_observe.py` exit 0 (observed #217 and #207 lines);
`python3 -m pytest tests/test_core_command_set_parity.py
tests/test_apps_file_search.py -q` = 22 passed, no new failures.
Commit: `fix: #207 collect plain-input alarms once per dispatch`.

