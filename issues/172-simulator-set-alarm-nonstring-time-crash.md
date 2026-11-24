# [P1] Simulator `set_alarm` passes a non-string `time` raw into `fromisoformat` and crashes dispatch; runner coerces it

- Status: open
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit (run #audit-2026-11-24)
- App/core paths:
  - `sim_agent_service/simulator.py:828-841` (`set_alarm`: `alarm_time = item.get("time", "")` passed raw to `alarm_svc.set_alarm`)
  - `sim_agent_service/simulator.py:1077` (`results = _dispatch(raw, services, agent_id, agent=agent)` — no exception guard)
  - `core/agent/runner.py:505-518` (`set_alarm`: `alarm_time = str(alarm_time)` before the service call)
  - `core/time/alarm_service.py:51-52` (`datetime.datetime.fromisoformat(alarm_time)` — `TypeError` on a non-string)

## Problem

The production runner string-coerces the alarm time, the simulator does not:

```python
# core/agent/runner.py:506-513
alarm_time = cmd_obj.get("time")
if not alarm_time: ...
else:
    alarm_time = str(alarm_time)
    ...
    result = self.alarm_svc.set_alarm(agent_id, alarm_time, ...)
```

```python
# sim_agent_service/simulator.py:828, 841
alarm_time = item.get("time", "")
...
alarm_id = alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
```

`AlarmService.set_alarm` calls `datetime.datetime.fromisoformat(alarm_time)`
(`core/time/alarm_service.py:52`). A valid JSON command such as
`{"command":"set_alarm","time":12345}` or `{"command":"set_alarm","time":["2026-11-25T00:00:00"]}`
therefore behaves differently:

- Runner: `fromisoformat("12345")` / `fromisoformat("['2026-...']")` raises
  `ValueError`, caught by `run()`'s broad handler, which records a failed run
  and re-raises to the caller — the harness loop survives.
- Simulator: `fromisoformat(12345)` / `fromisoformat([...])` raises `TypeError`
  inside the `set_alarm` branch. There is no `try` around that branch and
  `simulation_main` calls `_dispatch` unguarded at `:1077`, so the whole
  rehearsal session dies with a traceback.

This is the same class of rehearsal-path crash as the already-fixed #126
(non-string `command`) and #125 (non-string `time_type`), but those fixes
covered only those fields. #155 covers a *missing* `time`; #139 covers a
non-string `alarm_id` in `acknowledge_alarm`. None names `set_alarm`'s `time`
field. (Note `wait_until` is already guarded: its `fromisoformat` call sits
inside a `try/except` at `simulator.py:905-929`, so the asymmetry is isolated to
`set_alarm`.)

## Why it matters (vision link)

agent.md Testing rules #3: "`_dispatch` must always accept exactly what
production `AgentRunner` accepts … treat that as a P0 bug"; VISION.md:32
("Drift: simulator vs production `AgentRunner` accepting different things").
A human stepping into the agent's shoes cannot even replay a malformed model
command that production tolerates — the simulator crashes instead of showing
an observable error, breaking the human-simulation loop.

## Suggested fix

Apply the runner's `str(...)` coercion in the simulator's `set_alarm` branch
before calling `alarm_svc.set_alarm`, or better, move the coercion into a
shared helper in `core/agent/command_input.py` and call it from both paths so
the accepted input set cannot drift again. Keep the existing #102 message
clamp and #125 `time_type` normalization unchanged. Additionally wrap the
`set_alarm` service call so a `ValueError` from an unparseable string becomes
an observable `{"error": ...}` result rather than an unhandled exception
(mirroring `wait_until`'s bounded error path). Observe in `python -m
cli_service.server -s` that numeric/list/dict `time` values are consumed with
an error result and the session stays alive, matching production.

## Builder notes
(leave empty; builder fills in what it did + commit)
