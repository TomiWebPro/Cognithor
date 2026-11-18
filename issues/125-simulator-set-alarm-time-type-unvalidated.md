# [P0] Simulator `set_alarm` does not validate `time_type` while runner does

- Status: open
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `core/agent/runner.py:354-356` (validates `time_type`, also `:633-635`)
  - `sim_agent_service/simulator.py:716-721` (no validation)
  - `core/time/alarm_service.py:53, 74` (downstream consumption)

## Problem

Runner normalizes `time_type` to `("agent", "real")`:

```python
# core/agent/runner.py:354-356
time_type = cmd_obj.get("time_type", "agent")
if time_type not in ("agent", "real"):
    time_type = "agent"
```

The simulator passes the raw value straight through:

```python
# sim_agent_service/simulator.py:716, 721
time_type = item.get("time_type", "agent")
alarm_id = alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
```

So `{"command":"set_alarm","time":"...","time_type":"bogus"}` persists
`time_type="agent"` in production but `"bogus"` in the simulator — divergent
state. Worse, a non-string `time_type` (e.g. a list/dict) crashes the simulator
at the SQLite bind in `alarm_service.py:71-75`, while the runner normalizes it
to `"agent"` and succeeds. Note `wait_until` in the same simulator file *does*
validate (`:784-786`), so the asymmetry is isolated to simulator `set_alarm`.
Issue #094 explicitly left validation in the runner only; this closes that gap.

## Why it matters (vision link)

agent.md:39-43 (simulator `_dispatch` must accept exactly what `AgentRunner`
accepts) and VISION.md:32 — divergent persisted state and a rehearsal-path
crash break a human's ability to step into the agent's shoes.

## Suggested fix

Extract `normalize_time_type()` into `core/agent/command_input.py` and call it
from both runner branches and simulator `set_alarm` (and `wait_until`). Keep
the #102 message clamp separate. Observe one `set_alarm` smoke in
`python main.py -s` with a valid, invalid, and non-string `time_type` confirming
identical persisted state to the runner.

## Builder notes
(leave empty; builder fills in what it did + commit)
