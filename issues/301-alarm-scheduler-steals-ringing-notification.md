# [P1] `AlarmScheduler` consumes the `triggered` transition before either dispatch path can render the `[Alarm Ringing!]` banner

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/time/scheduler.py:60-99` — 1 s daemon flips `agent_alarms.triggered` for all agents
  - `core/time/alarm_service.py:23-48` (`build_alarm_notification`), `:51-67` (`collect_alarm_notification`), `:126-147` (`check_alarms`)
  - `core/agent/runner.py:119` and `sim_agent_service/simulator.py:300, 406, 1165` — the only consumers
  - Started in all three harnesses: `api_service/main.py:88-93`, `sim_agent_service/simulator.py:151-152`, `cli_service/interactive.py:128-133`
  - `tests/test_core_alarm_window_state_smoke.py:58, 80, 125` — tests stop the scheduler to observe alarm state

## Problem

The 1-second `AlarmScheduler` selects due alarms and flips the very column the agent-facing notification uses:

```python
# core/time/scheduler.py:71-88
rows = self._svc.query(
    """SELECT * FROM agent_alarms
     WHERE triggered = 0 AND alarm_time <= ?
     ORDER BY alarm_time ASC""", (now,))
for r in rows:
    ...
    cursor = self._svc.execute(
        "UPDATE agent_alarms SET triggered = 1 WHERE id = ? AND triggered = 0",
        (alarm_id,))
```

Its only output is `logger.info(...)` (`core/time/scheduler.py:90-93`) — no tab update, no past action, no context line. Both dispatch paths call `collect_alarm_notification` once per turn (`runner.py:119`, `simulator.py:406`), and that function treats `check_alarms()` as the authoritative source of "fresh" alarms:

```python
# core/time/alarm_service.py:61-67
fresh = alarm_svc.check_alarms(agent_id)
fresh_ids = {a["id"] for a in fresh}
previous = [a for a in alarm_svc.get_triggered_alarms(agent_id)
            if a["id"] not in fresh_ids]
return build_alarm_notification(fresh, previous)
```

By the time any turn runs, the daemon has already set `triggered = 1`, so `fresh` is empty and the banner builder takes the compact `previous` branch:

```python
# core/time/alarm_service.py:40-47
if previous:
    ...
    return f"[Alarms awaiting acknowledgement: {shown}{more}] — ..."
```

Net effect in live use: the agent receives a bare alarm ID with **no message and no acknowledge affordance**; the full `[Alarm Ringing!]` block from `alarm_service.py:32-39` is reachable only if a turn happens inside the ≤1 s window before the next tick. `agent.md:23` promises that `[Alarm Ringing!]` prepends context, but the normal case never delivers it. A human rehearsing cannot drive or inspect the transition — it is owned by a background timer, not by any dispatched command or tab. Tests only see the banner because they stop the scheduler (`tests/test_core_alarm_window_state_smoke.py:58, 80, 125`).

This is distinct from open #276 (scheduler's `update_agent(status="active")` idle wake), #289 (simulator eagerly collecting alarms on no-context commands), #207 (plain-input double collection), #248 (stale banner after in-turn acknowledge), #204 (banner length) and #215 (unbounded triggered fetch): none identifies the daemon's `triggered` write as the cause of the full banner being unreachable in both live paths.

## Why it matters (vision link)

VISION.md:35-36 — "vision breaks: … anything a human can't observe via the simulator"; VISION.md:7 — "Time is cognition here, not external cron", yet a cron-like daemon consumes the cognition event before the agent can see it. agent.md:20 — "State is tabs, not transcript" (no tab records the ring); agent.md:23 — "`[Alarm Ringing!]` prepends context" is a core promise of the harness. VISION.md:22 — a human must be able to step into the agent's shoes, which is impossible for a ≤1 s race.

## Suggested fix

Core-unavoidable: the alarm/memory tier is an explicit built-in (`agent.md:12`, `VISION.md:7`), not an app, and both dispatch paths already share `build_alarm_notification`. Keep that single source of truth — do not build a second banner string.

1. Give the scheduler its own marker instead of consuming the agent-facing transition: add e.g. `scheduler_woken INTEGER DEFAULT 0`; `_tick()` selects and sets only that column, still waking idle agents once (`scheduler.py:95-99`).
2. Keep `triggered` as the "agent has not yet been shown the ring" signal. Treat `triggered = 1 AND notified = 0` as fresh in `AlarmService.check_alarms()` and flip `notified = 1` only after the banner is actually rendered, so the full block survives until a real turn receives it (bounded to one delivery).
3. Alternatively, have the scheduler emit the ring through the same shared tab/past-action path both harnesses use, so it becomes observable state rather than a log line.

Observe, don't assert: set an alarm with a distinctive marker message, let >1 s of real time pass, then submit `{"command": "context"}` in `python -m cli_service.server -s` — the full `[Alarm Ringing!]` block with the message and acknowledge hint must appear exactly once, and a direct `AgentRunner.run()` turn must show the same block.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

