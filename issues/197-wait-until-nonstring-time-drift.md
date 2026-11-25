# [P0] Non-string `wait_until` time is accepted by the runner but rejected by the simulator

- Status: done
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

Fix-dept run on `build/test` (synced with `origin/main`: "Already up to date",
no conflict). All issues in the run prompt's candidate pool (071, 089, 098,
104, 105, 106, 120, 121, 122, 129, 130, 131, 132, 141, 142, 151, 158, 159,
160, 052, 072, 084, 147, 148, 149, 150, 102, 110, 111, 112) were already
`done`, as was every other open-tail P2/shared-helper item — following the
precedent recorded in #229, I took the lowest-numbered *open* issue whose fix
still needs a shared helper (#197). No concurrent run was editing this issue.
Did not touch any dept-owned app dir, `apps/_lib/`, `api_service/`,
`endpoint/`, README.md, BATCH-QUEUE.md or `queues/`.

Shared helper, core-unavoidable (VISION.md:13, COORDINATION.md rule 2):
- `core/agent/command_input.py`: added `coerce_time_value(value) -> str` — one
  definition of the `str()` coercion both dispatch paths apply to a present
  `wait_until` time before `datetime.fromisoformat`. `normalize_alarm_time`
  (the #172 helper) now delegates to it, so there is a single coercion
  primitive instead of two copies (suggested fix step 1).
- `core/agent/runner.py` and `sim_agent_service/simulator.py`: the `wait_until`
  branch in each path now calls the shared helper after the existing falsy
  guard. The simulator coerces inside the `else` branch, so `0`/`""`/`[]`
  still take the shared "time required for wait_until" branch and the runner's
  payload strings now match the simulator's (step 2). The time-type
  normalization, error payloads and past-action recording are unchanged.

No `apps/_lib/` edit was needed (the shared helper belongs to the frozen-core
command-input contract, not the gate-owned app helper library), so no new
`proposals/_lib-requests.md` entry was filed for this fix.

Observation (observe, don't assert) driving both paths side by side for
`time` = `20261125`, `"20261125"`, `20200101`, `""`, `"bogus"` and a proper
future ISO string: both now emit the same payload — numeric dates coerce and
parse instead of producing "Invalid time format", past dates report
"Target time is in the past", falsy values report "time required for
wait_until", `"bogus"` reports "Invalid time format: bogus", and a valid
future ISO time still yields `finished_waiting` on both paths (step 3).

Required verification:
- `python3 tests/sim_observe.py` → EXIT=0 (baseline EXIT=0); git/sim smoke
  lines and `OBSERVE SESSION COMPLETE` unchanged.
- `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed (baseline
  3 passed) — no new failures.
- Related parity suites (`tests/test_core_parity_wait_time_type.py`,
  `tests/test_core_command_set_parity.py`,
  `tests/test_core_parity_wait_until_missing_time.py`,
  `tests/test_core_config_wait_parity.py`,
  `tests/test_core_parity_residual_state_smoke.py`) → 53 passed.

Code fix + this status flip are one commit: `fix: 197 wait-until-nonstring-time-drift`.
