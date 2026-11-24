# [P2] Non-string `acknowledge_alarm.alarm_id` crashes the simulator but is coerced by the runner

- Status: done
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `sim_agent_service/simulator.py:747-758` (`acknowledge_alarm`: `alarm_id` passed raw to `alarm_svc.acknowledge_alarm`)
  - `core/agent/runner.py:362-368` (`acknowledge_alarm`: `alarm_id = str(alarm_id)` before the call)
  - `core/time/alarm_service.py:119-121` (`acknowledge_alarm` binds `alarm_id` into `SELECT ... WHERE id = ?`)

## Problem
The paths disagree on coercion of `alarm_id`:

```python
# simulator.py:747,753
alarm_id = item.get("alarm_id", "")
...
elif alarm_svc.acknowledge_alarm(alarm_id):   # raw
```
```python
# runner.py:364-365
alarm_id = cmd_obj.get("alarm_id")
if alarm_id is not None:
    alarm_id = str(alarm_id)                 # coerced
```

`AlarmService.acknowledge_alarm` binds `alarm_id` directly into a SQLite query (`core/time/alarm_service.py:119-121`). A non-string value (e.g. a list/dict from a JSON command) raises `sqlite3.ProgrammingError`, uncaught in the simulator's `_dispatch` — killing the rehearsal session — while the runner stringifies it, finds no match, and consumes the command cleanly. This is the same coercion class as #118 (note/diary payloads) and #125 (`time_type`) but for a different command/parameter those issues do not name. #080 concerned a different `acknowledge_alarm` failure (the unbound-result `UnboundLocalError`, already fixed).

## Why it matters (vision link)
agent.md Testing rules #3: simulator must accept exactly what the runner accepts; a malformed command must not crash the human's rehearsal path while production no-ops.

## Suggested fix
In the simulator, coerce `alarm_id` to `str` (matching the runner) before calling `alarm_svc.acknowledge_alarm`, so malformed input yields the normal "Alarm '…' not found" error path instead of an uncaught exception. Observe one smoke in `python main.py -s`: `{"command":"acknowledge_alarm","alarm_id":[...]}` returns an error without crashing dispatch.

## Builder notes
Fixed simulator-side only (frozen core untouched): `acknowledge_alarm` now
treats only a missing/`None` `alarm_id` as "alarm_id required" and
`str()`-coerces every non-None id before the SQLite bind, exactly as
`AgentRunner` does. A raw list/dict/int id now yields the normal
"Alarm '…' not found" error instead of raising `sqlite3.ProgrammingError`
and killing the rehearsal session. Observed via a scripted `_dispatch` smoke:
`[1,2]`, `{"k":"v"}`, `12345` and `""` all return structured errors with no
crash; `None` still returns "alarm_id required". Commit:
`fix: 139-acknowledge-alarm-nonstring-id-crash-drift`.
