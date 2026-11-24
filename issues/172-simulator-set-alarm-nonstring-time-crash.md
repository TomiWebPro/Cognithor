# [P1] Simulator `set_alarm` passes a non-string `time` raw into `fromisoformat` and crashes dispatch; runner coerces it

- Status: done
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

Fix-dept run on `build/test`: `git fetch origin && git merge origin/main`
reported "Already up to date" (no conflict). Every issue in the assigned
candidate list (015/023/030/046/051/053/056/059/061/065/086/090/096) is already
`done` from earlier runs, so per "never duplicate another run's work" and
"oldest open P1 first" I took #172 — the lowest-numbered *open* P1 issue with
Area: drift. No dept-owned app dir, `apps/_lib/`, README.md, BATCH-QUEUE.md or
`queues/` was touched.

What changed:
- `core/agent/command_input.py`: added shared `normalize_alarm_time(value)`
  (`str(...)` coercion) next to `normalize_time_type`, so the accepted `time`
  input set lives in one place for both dispatch paths.
- `core/agent/runner.py`: `set_alarm` now uses the shared coercion and wraps
  `AlarmService.set_alarm` in `try/except (TypeError, ValueError)`; a bad time
  records one `{"error": "Invalid time format: ..."}` assistant outcome via
  `_record_command_outcome` instead of raising out of the turn. Success and
  "time is in the past" payloads are unchanged.
- `sim_agent_service/simulator.py`: mirrored the same coercion/guard in the
  rehearsal `set_alarm` branch — error result, matching past action, context
  refresh, and a live session (previously a raw non-string `time` raised
  `TypeError` straight out of unguarded `_dispatch` and killed the CLI).
- Tests that deliberately pinned the old crash behavior were updated to observe
  the fixed behavior on both paths: `test_core_parity_alarm_time_coercion_smoke.py`,
  `test_core_time_alarm_parse_edges_smoke.py`,
  `test_core_parity_omitted_input_smoke.py`. Wordings/ids are still never
  asserted — only no-crash + one error outcome + zero alarm rows.
- `tests/sim_observe.py`: added a #172 observation block; int/list/dict `time`
  values show `types=['error','context']` with an observable error and
  `alarms before=6 after=6` — the session stays alive.

Verification (observe, don't assert):
- `python3 tests/sim_observe.py` → EXIT=0; read the new `### #172` lines
  (numeric/list/dict times consumed as errors, no crash) plus the closing
  `OBSERVE SESSION COMPLETE`.
- `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed (baseline
  3 passed), no new failures.
- Extra: the three touched alarm tests pass (10/10); `pytest -k "alarm or
  wait_until or command_input"` → 168 passed; the full suite is 718 passed /
  1 unrelated flaky failure (`test_apps_workflow.py::test_open_execute_and_observe`
  hit a `RecursionError` only in the combined run and passes in isolation).

Commit: `fix: 172-simulator-set-alarm-nonstring-time-crash` (this commit;
resolve its hash with `git log --grep='^fix: 172-' --format=%H -1`).
