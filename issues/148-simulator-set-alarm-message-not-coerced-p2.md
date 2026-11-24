# [P2] Simulator `set_alarm` passes a non-string `message` raw into SQLite and crashes the rehearsal

- Status: done
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18-v2)
- App/core paths:
  - `sim_agent_service/simulator.py:720-741` (`set_alarm`: `message = item.get("message", "")`, passed raw at `:732`)
  - `core/agent/runner.py:380-385` (`message = str(cmd_obj.get("message", "") or "")[:500]`)
  - `core/time/alarm_service.py:71-75` (`message` bound as a SQLite INSERT parameter)

## Problem
The runner coerces the optional alarm message to a string (and clamps it):

```python
# core/agent/runner.py:383
message = str(cmd_obj.get("message", "") or "")[:500]
```

The simulator passes the raw JSON value through:

```python
# sim_agent_service/simulator.py:726,732
message = item.get("message", "")
alarm_id = alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
```

A dict/list `message` reaches `sqlite3` and raises `ProgrammingError: Error binding parameter 4 — probably unsupported type` (`core/time/alarm_service.py:71-75`). `_dispatch` has no guard around `set_alarm` and `simulation_main` does not catch it, so the **entire rehearsal session aborts**, while production stores the stringified message cleanly. Falsy non-strings also diverge (`0`/`False`/`[]` → `""` via `or ""` in the runner; stored raw by the simulator).

Concrete trigger: `{"command":"set_alarm","time":"<valid future ISO>","message":{"note":"x"}}`.

Distinct from #102 (message *length* clamp only — its builder explicitly left other behavior unchanged), #125 (`time_type` validation), #118 (note/diary value coercion) and #139 (`alarm_id` crash) — none covers the `message` value type.

## Why it matters (vision link)
agent.md rule 3: simulator `_dispatch` must accept exactly what `AgentRunner` accepts; VISION.md:22-23 requires the human-simulation path to stay usable. A malformed-but-tolerated command must not kill rehearsal when production survives it — this is the same rehearsal-crash class already filed for `alarm_id`/`time_type`, but for `message` it is open.

## Suggested fix
Coerce `message` to `str` in the simulator `set_alarm` branch exactly as the runner does, and move the coercion into the shared `core/agent/command_input.py` normalizer used by both paths so it cannot drift again. Keep the #102 length clamp separate and unchanged. Observe via `python main.py -s`: a `set_alarm` with a dict/list message no longer aborts the session and persists the same stringified value the runner would; a normal string message is unaffected.

## Builder notes
- Added `normalize_alarm_message(value)` to `core/agent/command_input.py`
  (`return str(value or "")`) as the single coercion contract for both dispatch
  paths. `core/agent/runner.py` now calls it inline before the existing #102
  `[:MAX_ALARM_MESSAGE_CHARS]` clamp; `sim_agent_service/simulator.py` calls the
  same helper before its unchanged #102 clamp. No `apps/_lib/` files touched.
- Observed both stacks via a direct runner/simulator drive on temp DBs:
  dict/list messages (`{"note":"x"}`, `["a","b"]`) and falsy values
  (`0`, `False`, `[]`, `None`) no longer abort rehearsal — `set_alarm` persists
  the same stringified value in both paths; a plain string and the #102 long
  message clamp are unaffected.
- `python3 tests/sim_observe.py` exits 0;
  `pytest tests/test_apps_file_search.py -q` reports 3 passed (no new failures).
- Commit: `fix: 148-simulator-set-alarm-message-not-coerced-p2`.
