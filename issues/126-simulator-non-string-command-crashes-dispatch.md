# [P0] Non-string `command` value crashes simulator dispatch but is tolerated by runner

- Status: open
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
(leave empty; builder fills in what it did + commit)
