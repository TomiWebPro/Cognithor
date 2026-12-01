# [P2] Acknowledged alarms keep ringing in the saved / rehearsed context

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `core/agent/runner.py:119` (alarm notification collected once, before command handling)
  - `core/agent/runner.py:129-133` (pre-LLM context saved with the banner)
  - `core/agent/runner.py:578-593` (`acknowledge_alarm` branch deletes the alarm)
  - `core/agent/runner.py:206-212` (end-of-turn rebuilt context re-prepends the **same stale** `alarm_notification`)
  - `sim_agent_service/simulator.py:406` (collected once per dispatch)
  - `sim_agent_service/simulator.py:408-419` (`_ctx()` closure reuses it for every context emitted in the batch)
  - `sim_agent_service/simulator.py:951-983` (acknowledge branch)
  - `core/time/alarm_service.py:23-48` (`build_alarm_notification`), `:51-67` (`collect_alarm_notification` calls `check_alarms`), `:153-172` (`acknowledge_alarm` deletes the row)

## Problem

The `[Alarm Ringing!]` decoration is captured once at the start of a turn/dispatch and re-prepended to every later context snapshot, even after a successful `acknowledge_alarm` has removed the alarm from the database. Observed on both paths:

1. Set a due alarm with message `WAKE-UP-MARKER`, advance agent time.
2. Acknowledge it in the same turn/batch (`[{"command":"acknowledge_alarm",...},{"command":"context"}]`).
3. `get_triggered_alarms()` now returns `[]`, but the next emitted **and** the saved context still begin:

```
[Alarm Ringing!]
  WAKE-UP-MARKER (id=...)
  Acknowledge: {"command": "acknowledge_alarm", "alarm_id": "..."}
```

The DB state and `__time__` pending list are correct; only the prepended decoration is stale. Production raises no error and the simulator shows the same false state, so a human rehearsing the turn has no signal that the alarm was actually cleared (and may acknowledge it again forever).

## Why it matters (vision link)

VISION.md:7 calls agent-own simulated time + alarms "cognition here, not external cron"; `agent.md`:23 says `[Alarm Ringing!]` **prepends context** — it is part of the agent's world view. VISION.md:22-23 and :36 require a human to observe that world faithfully through the simulator and forbid anything invisible there. A banner for an alarm that no longer exists is false world state persisted into the agent's saved context, breaking the "tabs/saved context are the single source of truth" contract (agent.md:20).

## Suggested fix

Core-local, unavoidable: the same pre-captured string is re-used by both dispatch paths, so this must be fixed in the shared alarm-service/context code, not in an app.

1. Split "fire due alarms" from "render current alarm state." Keep `collect_alarm_notification()` for the first/pre-LLM snapshot (it calls `check_alarms` and captures the ids that fired).
2. Add a render-only helper in `core/time/alarm_service.py`, e.g. `render_alarm_notification(agent_id, fresh_ids)` that reads `get_triggered_alarms(agent_id)`, retains the ids captured as fresh at turn start, and calls `build_alarm_notification(fresh, previous)` — **without** calling `check_alarms` again. When an id was acknowledged it disappears from the triggered set, so the banner for it becomes empty.
3. Use that helper for the post-command rebuild in `runner.py:206-212` and for simulator `_ctx()` contexts emitted after commands (`simulator.py:408-419`), keeping both paths byte-identical per agent.md testing rule 3.
4. Verify by observation: after acknowledging in a batch/turn, read the next emitted context and the saved agent context in `python -m cli_service.server -s` — neither may contain `[Alarm Ringing!]` for the acknowledged id, while an unacknowledged alarm must still render its full banner.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

