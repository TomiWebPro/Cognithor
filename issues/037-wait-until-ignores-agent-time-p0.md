# [P0] `wait_until` ignores `time_type` and simulated agent clock (runner/simulator drift from TimeService)

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `core/agent/runner.py:385-399` (`_handle_alarm_wait_commands`, `wait_until` branch)
  - `sim_agent_service/simulator.py:778-803` (`_dispatch`, `wait_until` branch)
  - `core/time/time_handler.py:46,73` (advertised command forms)
  - `core/core_explanation.md:328,349,411` (protocol/docs mention `time_type` for `wait_until`)

## Problem
`wait_until` computes the delay against real wall clock time only, regardless of whether the agent is operating on simulated/agent time:

Runner:
```python
elif command == "wait_until":
    target_str = cmd_obj.get("time")
    if target_str is not None:
        target_str = str(target_str)
        try:
            target_dt = _datetime.datetime.fromisoformat(target_str)
            now = _datetime.datetime.now(_datetime.timezone.utc)
            if target_dt.tzinfo is None:
                target_dt = target_dt.replace(tzinfo=_datetime.timezone.utc)
            diff = (target_dt - now).total_seconds()
            if diff > 0:
                wait_seconds = diff
        except Exception:
            logger.warning("Agent %s sent invalid wait_until time: %s", agent_id, target_str)
        consumed = True
```

Simulator does the same real-now comparison (`now = __import__('datetime').datetime.now(__import__('datetime').timezone.utc)`) and never reads `time_type` or consults `time_svc`. `set_alarm` correctly accepts `time_type` and routes through `AlarmService/TimeService`, but `wait_until` cannot align with agent-time schedules/scales.

## Why it matters (vision link)
VISION.md states "Time is simulated (agent-own clock + alarms)... Time is cognition here, not external cron." A wait primitive that ignores agent time produces incorrect pauses (too long/short or "in the past" errors) when `TimeService` scaling/epoch differs from real time, breaking agent routines and making simulator/production timing semantics inconsistent for the same command.

## Suggested fix
In one session, make `wait_until` time-aware in both runner and simulator:
1. Read `time_type = cmd_obj.get("time_type", "agent")` (or infer consistently with alarms/docs) and, when `time_type == "agent"` and `self.time_svc`/`services["time_svc"]` is available, compute `now`/target diff in agent time via `TimeService` helpers (convert target to comparable agent/real epoch as appropriate) instead of `datetime.now(timezone.utc)`.
2. Preserve current real-time behavior for `time_type == "real"` and keep result shape (`wait` seconds / finished_waiting payload) unchanged.
3. Keep parsing/validation and simulator-vs-runner behavior identical (`sim_agent_service/simulator.py` must accept what production accepts per `agent.md` Testing rules).

## Builder notes
- Made `wait_until` time-aware in `core/agent/runner.py` and `sim_agent_service/simulator.py`: reads `time_type` (`agent` default), computes agent diff via `time_svc.now()` and converts to real wait seconds via `time_svc.get_ratio()` when `time_type=="agent"` and time service available; preserves real-clock behavior for `time_type=="real"` and existing result/error shapes.
- Updated simulator `help` usage for `wait_until` to include `time_type` for parity with docs/protocol.
- Observed: `python3 tests/sim_observe.py` completed successfully (full scripted session). Targeted simulator dispatch observe with ratio 60x showed agent-time target +120s -> `duration_seconds: 2.0`, and real `time_type` past target -> `{"error":"Target time is in the past"}`. No queue item taken (open P0 issue existed). No commit created in this run.
