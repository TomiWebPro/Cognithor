# [P0] Non-string `wait_until` time is accepted by the runner but rejected by the simulator

- Status: open
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/agent/runner.py:557` (`target_str = cmd_obj.get("time")`), `:566` (`target_str = str(target_str)`), `:570` (`fromisoformat(target_str)`), `:586-588` (`wait_seconds = diff` + success payload)
  - `sim_agent_service/simulator.py:950` (`target = item.get("time", "")`), `:959` (`fromisoformat(target)` — raw value, no coercion), `:980` (`{"error": f"Invalid time format: {target}"}`)
  - `core/agent/command_input.py` — natural home for a shared coercion predicate
  - Contrast: `issues/165-wait-until-empty-time-error-drift.md` (done) covers only the *falsy* `time` guard, and `issues/172-simulator-set-alarm-nonstring-time-crash.md` is scoped to `set_alarm`

## Problem

The two paths apply different coercion to a present-but-non-string `time`, so
the same command is a real wait in production and an error in rehearsal:

```python
# core/agent/runner.py:557-570
target_str = cmd_obj.get("time")
if not target_str:
    ...
else:
    target_str = str(target_str)                         # coerces int/float/...
    target_dt = _datetime.datetime.fromisoformat(target_str)

# sim_agent_service/simulator.py:950,959,980
target = item.get("time", "")
...
target_dt = _dt.datetime.fromisoformat(target)           # raw value
...
except Exception:
    payload = {"error": f"Invalid time format: {target}"}
```

Python's `datetime.fromisoformat` accepts basic-format dates such as
`"20261125"`. Repro `{"command":"wait_until","time":20261125}`:

- Runner: `str(20261125)` → `"20261125"` → parses to 2026-11-25 → sets a real
  multi-hour wait and records `{"status":"finished_waiting", ..., "until":"20261125"}`.
- Simulator: `fromisoformat(20261125)` raises `TypeError`, caught at `:980`, so
  it returns `{"error":"Invalid time format: 20261125"}` and waits nothing.

`{"command":"wait_until","time":20200101}` diverges too: the runner emits
`"Target time is in the past"` (`:978` equivalent) while the simulator emits
`"Invalid time format: 20200101"`. #165 aligned only the empty-string guard and
explicitly kept the runner's `str()` coercion; #172 states that `wait_until`'s
`fromisoformat` "sits inside a `try/except`" and declares the asymmetry
isolated to `set_alarm` — both left this coercion gap untouched. A small local
model emitting a numeric date is a first-class target (VISION.md:5-6).

## Why it matters (vision link)

agent.md Testing rule 3 (lines 38-42) is binding: "`sim_agent_service/simulator.py`
`_dispatch` must always accept exactly what production `AgentRunner` accepts …
Any drift breaks a human's ability to step into the agent's shoes — treat that
as a P0 bug." VISION.md:32 names simulator-vs-runner divergence as a first-class
audit lens, and VISION.md:22-23 requires the human rehearsing in the simulator
to see what the agent will actually do. Here the human sees a clean refusal for
a command that makes the production agent sleep for hours.

## Suggested fix

1. Define one shared coercion helper in `core/agent/command_input.py`, e.g.
   `coerce_time_value(v) -> str | None`: return `None` for falsy values, else
   `str(v)`, so both paths use the identical accepted input set. This is a
   frozen-core edit, so state core-unavoidable per VISION.md:13 and
   COORDINATION.md rule 2.
2. Consume it at `simulator.py:950-959` and `runner.py:557-570`, keeping the
   existing `"time required for wait_until"` falsy error, the
   `"Invalid time format: ..."` / `"Target time is in the past"` payloads, the
   `time_type` normalization and the past-action recording untouched.
3. Observe (don't assert) via `python -m cli_service.server -s` and a runner
   trace: for `20261125`, `"20261125"`, `20200101`, `""`, `"bogus"` and a proper
   ISO string, both paths agree on accept/reject, the emitted payload and the
   stored past action; a valid future ISO time still waits on both.

## Builder notes
(leave empty; builder fills in what it did + commit)
