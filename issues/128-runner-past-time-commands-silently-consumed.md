# [P1] Runner silently consumes past-time `set_alarm`/`wait_until`; simulator surfaces an error

- Status: done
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
Fixed on `build/test` (synced `origin/main` first — clean, no conflicts). All 13
candidates named in the loop prompt were already `done`. Skipped the lower open
P1 drift/waste issues to avoid duplicating concurrent runs in this shared
worktree: another fix run was actively on #111 (its edit also added `open`/
`close` to the embedded set, i.e. #117's scope), and a second run took the P2
shared-helper tail. #128 is the lowest open P1 drift issue outside all of that
and outside every dept-owned app dir.

Observation first: the original defect described here (runner silently
consuming past-time `set_alarm`/`wait_until`) was already fixed by `b4ce7a0`
(`fix: #042 ...`, 2026-11-18) — the issue file was left stale. Driving both
paths with a 2000-01-01 target showed identical assistant past-action rows:
`{"error": "Alarm time is in the past"}` and `{"error": "Target time is in the
past"}`. What remained of this issue's suggested fix was the hardening step:
the two payload strings were still duplicated across the runner and simulator,
so a future wording edit could re-introduce the drift.

What changed (completes the issue's "share the error payload strings" step):
- `core/agent/command_input.py` — added `PAST_ALARM_ERROR` and
  `PAST_WAIT_UNTIL_ERROR` next to the other shared cross-path bounds, so there
  is one definition of each observable error string.
- `core/agent/runner.py` — the `set_alarm` past-time outcome and the
  `wait_until` past-target payload now use those shared constants instead of
  inline literals; `_record_command_outcome` / result shapes are unchanged.
- `sim_agent_service/simulator.py` — the matching `set_alarm` / `wait_until`
  error payloads use the same constants, so wording/state cannot re-diverge.
- No core behavior change beyond de-duplicating the strings; no `apps/_lib/`,
  README.md, BATCH-QUEUE.md, `queues/` or dept-owned app dir edited; no
  `proposals/_lib-requests.md` entry needed (shared home is `core/agent/`,
  dependency-light and already imported by both dispatch paths).

Verified: direct both-path observation after the change printed the same four
error rows on simulator and runner (`OBS_EXIT=0`); `python3 tests/sim_observe.py`
EXIT=0, `OBSERVE SESSION COMPLETE`, 0 tracebacks; `python3 -m pytest
tests/test_apps_file_search.py -q` → 3 passed, no new failures vs baseline.
Committed locally on `build/test`; nothing pushed.

Commit: `4b775a5` (`fix: 128-runner-past-time-commands-silently-consumed`).
