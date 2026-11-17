# [P1] Runner `wait` command accepts/consumes non-positive duration unlike simulator

- Status: open
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `core/agent/runner.py:304-313` (`_handle_commands_in_order`, `wait` branch)
  - `sim_agent_service/simulator.py:771-785` (`_dispatch`, `wait` branch)

## Problem
Production runner and simulator validate `wait` durations differently.

Runner (unified command pass) consumes any `wait` whose `duration` parses as a float, without requiring it to be positive:

```python
elif command == "wait":
    duration = cmd_obj.get("duration")
    if duration is not None:
        try:
            wait_seconds = float(duration)
            logger.info("Agent %s requested wait of %.1f seconds", agent_id, wait_seconds)
            consumed = True
        except (TypeError, ValueError):
            pass
```

Simulator rejects non-positive waits and returns an error result instead:

```python
elif command in ("wait",):
    duration = item.get("duration", 0)
    try:
        duration = float(duration)
    except (ValueError, TypeError):
        duration = 0
    if duration <= 0:
        err = {"error": "duration must be a positive number"}
        results.append({"type": "error", "data": err})
    else:
        result = {"status": "finished_waiting", "duration_seconds": duration}
        results.append({"type": "result", "command": "wait", "data": result})
        ...
```

As a result, inputs like `{"command":"wait","duration":0}` or negative durations can be accepted/stripped by production while the simulator reports an error, and production may propagate a zero/negative wait value to the caller.

## Why it matters (vision link)
`agent.md` / VISION.md require simulator-production parity: "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts..." Drift in command validation/consumption means a human cannot reliably rehearse agent behavior in the simulator, and invalid waits may be handled inconsistently at runtime.

## Suggested fix
One-session parity fix in `core/agent/runner.py`:
1. In `_handle_commands_in_order`, only treat `wait` as valid/consumed when `duration` parses to a float `> 0`; set `wait_seconds` and log only in that case.
2. For missing/invalid/non-positive durations, do not silently accept them as successful waits. Align behavior with simulator expectations as closely as the runner's text-stripping/return model allows (e.g. avoid consuming as a valid wait and/or record an explicit assistant/past-action error consistent with existing runner error-reporting patterns) so invalid wait commands are not treated as successful no-op waits.
3. Keep valid positive `wait` semantics unchanged (including last-wins when multiple waits appear, as today).
4. Manually observe in `python main.py -s` and compare with runner-side handling logic that `wait` with `duration <= 0` is rejected consistently, while positive durations behave the same.

## Builder notes
(leave empty; builder fills in what it did + commit)
