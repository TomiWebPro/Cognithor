# [P1] `PUT /time/config` is the only clock control — global, REST-only, with no command or cause line

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/routers/time_router.py:29-55` (`set_time_config` — the only writer)
  - `core/time/time_service.py:50-56` (`time_config` table has only `key,value`, no `agent_id`) and `:86-104` (`set_config` mutates memory + DB)
  - `core/agent/runner.py:349-369` and `sim_agent_service/simulator.py:659-702` — the only `config` command handles `max_past_actions`; neither accepts any time-setting command
  - `core/time/alarm_service.py:126-147` (`check_alarms`), `core/diary/diary_service.py:47` (`_today`) — consumers of the clock
  - `grep -rn "set_time\|time_config\|real_epoch\|agent_epoch" core/agent/runner.py sim_agent_service/simulator.py` returns nothing; `grep -rn "record_action" api_service/` returns zero

## Problem

The simulated clock is driven exclusively through a REST route:

```python
# api_service/routers/time_router.py:43-47
cfg = time_svc.set_config(
    real_epoch=real_epoch, agent_epoch=agent_epoch,
    ratio=float(ratio) if ratio is not None else None,
)
```

```sql
-- core/time/time_service.py:51-55
CREATE TABLE IF NOT EXISTS time_config (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL          -- no agent_id: ONE clock for every agent
);
```

There is no brace command in `AgentRunner` and none in `simulator._dispatch` to set or jump agent time. The REST route records no past action (`api_service/` has zero `record_action` calls) and emits no cause line into any tab.

A clock jump is among the most consequential world changes possible: it fires every due alarm (`AlarmService.check_alarms`), changes the diary date (`diary_service._today`), ages notes toward interaction/expiry, and rewrites `__time__`. Yet the only way to cause it is an external REST call. The *value* becomes visible on the next rebuild, but the *cause* is invisible and unreplayable — a human cannot step through "the moment the clock jumped." Because `time_config` has no `agent_id`, a single call warps **every** agent's clock, contradicting the agent-own clock model.

Not already filed: #303 (open) is a **validation** bug (non-finite `ratio` wedges the clock) and mentions "every agent clock" only in passing — it never discusses observability, a missing simulator command, or per-agent scoping. #320 (open) explicitly scopes itself to REST writes into *notes/diary/alarms* and never names `time_router` or `time_config`. #276/#301 concern the scheduler/alarm transition, not the clock source. No issue names the time-config route as an unobservable global mutation.

## Why it matters (vision link)

`VISION.md:7` — "Time is simulated (agent-own clock + alarms)". `agent.md:23` — "Agent-own simulated time ... Time is cognition here". `VISION.md:22-23` — "a human must always be able to step into the agent's shoes." `VISION.md:35-36` — the auditor's lens is "anything a human can't observe via the simulator." A global, command-less, cause-less clock mutation makes the human's observed world incomplete and unreproducible.

## Suggested fix

Frozen-`api_service` exception (as used by #310/#319/#320/#332), one session:

1. Add a `set_time` command (`real_epoch` / `agent_epoch` / `ratio`) to `AgentRunner` and to `simulator._dispatch`, delegating to the shared `TimeService` and returning a bounded result payload.
2. Emit one compact, bounded past-action row in both dispatch paths **and** in `time_router.set_time_config` via the shared writer (`app.state.past_actions_svc`), recording only the three values — never a rendered tab body.
3. Surface one canonical line in the `__time__` tab showing the last clock change so the rebuilt context explains why alarms fired / the date changed.
4. Longer-term (separate issue if it needs a schema change): give `time_config` an `agent_id` column so the clock becomes tab-authoritative rather than process-global.
5. Verify by observation: jump the clock in the simulator and confirm the rebuilt context shows the cause line and the same alarm/note consequences as the REST route. Run `tests/sim_observe.py` and the alarm-ring smoke tests, and read the full output.

## Builder notes
Batch-final (7fccdae, merged d253857): fix + regression test; targeted + sim_observe green.
