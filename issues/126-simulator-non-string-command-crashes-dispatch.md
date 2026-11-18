# [P0] Non-string `command` value crashes simulator dispatch but is tolerated by runner

- Status: done
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `sim_agent_service/simulator.py:403-404` (no coercion)
  - `core/agent/runner.py:223` (defensive `str()`)
  - `sim_agent_service/simulator.py:949` (no exception guard around dispatch)

## Problem

Valid JSON like `{"command": 5}` parses in both paths, but the runner coerces
the value before use while the simulator does not:

```python
# core/agent/runner.py:223
command = normalize_command(str(cmd_obj.get("command", "")).lower())

# sim_agent_service/simulator.py:403-404
command = item.get("command", "").lower().lstrip("/")
command = normalize_command(command)
```

The runner coerces `5` to `"5"`, sees an unrecognized command, and silently
leaves the block in the response. The simulator calls `.lower()` on an `int` →
`AttributeError`, uncaught in `_dispatch`; `simulation_main` has no try around
the call (`:949`), so the entire simulator session crashes. Production
tolerates the malformed command; the human rehearsal path dies — parity and
observability drift.

## Why it matters (vision link)

agent.md:39-43 and VISION.md:32 — error-handling drift that breaks "step into
the agent's shoes."

## Suggested fix

Coerce before use in `simulator.py:403` to match `runner.py:223`:
`command = str(item.get("command", "")).lower().lstrip("/")`. Preferably put
the `str()` into the shared `core/agent/command_input.py` helper used by both
paths alongside `normalize_command`. Observe via `python main.py -s` that a
non-string `command` value is tolerated exactly as in production.

## Builder notes

Fixed on `build/fix` (commit: `fix: #126 coerce non-string command in simulator dispatch to match runner`).

- Selection note: oldest open P0 overall are #088/`fetch_url` (net), #095/`sqlite_query` (fs) and #099/`python_sandbox` (dev) — all app-local fixes inside dept-owned app dirs, which the fix loop must never touch (COORDINATION hard rule 4). #126 is the oldest open P0 whose fix lives outside any dept-owned app dir.
- Root cause: simulator `_dispatch` called `.lower()` directly on the raw `command` value (`sim_agent_service/simulator.py:404`), so a valid JSON object like `{"command": 5}` raised `AttributeError`, uncaught in `_dispatch` and fatal to the whole rehearsal session. The production `AgentRunner` already defends with `str(...)` at `core/agent/runner.py:224`.
- Fix: wrapped the simulator value in `str(...)` before `.lower().lstrip("/")`, matching the runner's defensive coercion. Kept the simulator-only leading-slash strip unchanged (that difference is tracked separately in #110 — not duplicated here). A core/helper refactor was unnecessary for a one-line coercion; the change is confined to the simulator dispatch path (no dept-owned app dir, no `apps/_lib/`).
- Added a `#126` observation block to `tests/sim_observe.py` driving four non-string `command` values (int, list, dict, None) through the real `dispatch` -> `_dispatch` path (mirrors the #125 precedent).
- Observed via `python3 tests/sim_observe.py` (EXIT=0): all four cases returned a single `error` result (`Unknown command: 5`, `Unknown command: ['context']`, `Unknown command: {'x': 1}`, `Unknown command: none`) with no `CRASH`/traceback — malformed commands are now tolerated exactly as in production instead of killing the session. Full observation session completed cleanly.
