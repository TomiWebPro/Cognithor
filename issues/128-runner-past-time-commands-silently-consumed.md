# [P1] Runner silently consumes past-time `set_alarm`/`wait_until`; simulator surfaces an error

- Status: open
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `core/agent/runner.py:357-362` (`set_alarm` return ignored, `consumed=True`)
  - `core/agent/runner.py:402-406` (`wait_until` no else branch)
  - `sim_agent_service/simulator.py:721-730` (`set_alarm` error result + past action)
  - `sim_agent_service/simulator.py:802-812` (`wait_until` error result + past action)

## Problem

Two failed past-time commands are stripped and silently ignored in production
but produce explicit, observable error results in the simulator.

`set_alarm` with a past time — runner:

```python
# core/agent/runner.py:357-362
result = self.alarm_svc.set_alarm(...)
if result:
    logger.info(...)
else:
    logger.warning("Agent %s attempted to set alarm in the past: ...")
consumed = True
```

No error is returned to the agent; only a server-side log. The simulator
(`:726-729`) appends `{"error": "Alarm time is in the past"}`, records a past
action, and refreshes context.

`wait_until` with a past target — runner:

```python
# core/agent/runner.py:402-406
if diff > 0:
    wait_seconds = diff
...
consumed = True
```

No `else` branch; a past target is silently swallowed and `run()` returns no
`wait` key. The simulator (`:805-814`) appends
`{"error": "Target time is in the past"}` and records a past action.

An agent rehearsing in `python main.py -s` learns the command failed and can
retry; the production agent gets no feedback and believes it succeeded. #078
is specifically `wait.duration <= 0` (not `wait_until`), #040 is `execute`, and
#042 concerns missing past-action records — none cover error surfacing for
these two commands.

## Why it matters (vision link)

agent.md:39-43 and VISION.md:32 — feedback visible only in one path breaks
parity and human observability.

## Suggested fix

Give the runner's unified pass an error-feedback channel (analogous to how
`_do_execute` records structured error past actions at `runner.py:773-800`):
for past-time `set_alarm`/`wait_until`, record a compact `{"error": ...}`
assistant past action and/or leave an observable result marker instead of
silently consuming. Share the error payload strings with the simulator via
`core/agent/command_input.py` so wording/state cannot re-diverge. Observe one
past-time smoke per command in `python main.py -s` and production runner.

## Builder notes
(leave empty; builder fills in what it did + commit)
