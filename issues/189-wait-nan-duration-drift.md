# [P0] `wait` with NaN duration is accepted by the simulator but rejected by the runner

- Status: open
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `sim_agent_service/simulator.py:934-948` (guard at `:940`, success payload at `:944-947`)
  - `core/agent/runner.py:531-555` (accept predicate at `:539`, reject branch at `:547-555`)
  - `core/agent/command_input.py` (home for a shared positive-duration predicate)

## Problem

The two paths use predicates that are **not complements over IEEE-754 NaN**, so the same valid command is a successful wait in rehearsal and a rejected wait in production:

```python
# simulator.py:935-947
duration = item.get("duration", 0)
try:
    duration = float(duration)
except (ValueError, TypeError):
    duration = 0
if duration <= 0:                       # NaN <= 0 -> False -> ACCEPT
    err = {"error": "duration must be a positive number"}
else:
    result = {"status": "finished_waiting", "duration_seconds": duration}
    results.append({"type": "result", "command": "wait", "data": result})
    past_actions_svc.record_action(agent_id, "assistant", json.dumps(result), ...)

# runner.py:533-547
try:
    wait_candidate = float(duration)
except (TypeError, ValueError):
    wait_candidate = None
if wait_candidate is not None and wait_candidate > 0:   # NaN > 0 -> False -> REJECT
    ...
else:
    self._record_command_outcome(agent_id, {
        "error": "duration must be a positive number",
    })
```

Input repro: `{"command":"wait","duration":"nan"}` — or the bare JSON literal `NaN`, which Python's `json.loads` accepts by default (also `"NaN"`, `Infinity`).

- Simulator: emits `{"status":"finished_waiting","duration_seconds":NaN}`, and `json.dumps` writes a **bare `NaN` token (invalid JSON)** into `__past_actions__`, where it is re-rendered on every turn.
- Runner: emits `{"error":"duration must be a positive number"}`, records that error row, sets no wait.

Issues #078 and #187 closed the `0` / negative / missing / `"abc"` cases with exactly these `<= 0` and `> 0` predicates; neither considered NaN, so the hole survived both fixes.

## Why it matters (vision link)

VISION.md:32 drift lens "simulator vs production `AgentRunner` accepting different things." agent.md:38-42 Testing rule 3 makes this binding: "`_dispatch` must always accept exactly what production `AgentRunner` accepts … Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." A human rehearsing a `wait` sees a success the real agent will refuse.

## Suggested fix

1. Add one shared finite-positive predicate in `core/agent/command_input.py`, e.g. `is_positive_duration(v)`: coerce with `float(v)` (return `None` on `TypeError`/`ValueError`), then require `math.isfinite(x) and x > 0`.
2. Consume it at `simulator.py:935-940` and `runner.py:533-539` so `NaN` **and** `Infinity` are rejected identically on both paths, with the existing structured `{"error": "duration must be a positive number"}` payload.
3. Observe via `python -m cli_service.server -s`: for `"nan"`, `"NaN"`, `NaN`, `Infinity`, `0`, `"abc"` and `1.5`, simulator and runner must produce the same accepted/rejected decision and the same past-action row; a valid wait still succeeds. Keep result shapes unchanged.
