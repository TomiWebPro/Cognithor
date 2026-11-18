# [P1] Runner `wait` command accepts/consumes non-positive duration unlike simulator

- Status: done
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
- Fixed parity drift in `core/agent/runner.py` `_handle_commands_in_order` (`wait` branch): only a duration that parses to a float `> 0` is accepted as a valid wait (sets `wait_seconds`, logs, records `finished_waiting`). Missing, non-numeric, zero and negative durations now record the simulator's exact structured error `{"error": "duration must be a positive number"}` via `_record_command_outcome` and are consumed/stripped instead of silently becoming successful no-op waits. Positive-wait semantics (incl. last-wins across multiple waits) unchanged. No changes to dept-owned app dirs or `apps/_lib/`.
- Skipped the older open P0s (#088 fetch_url, #095 sqlite_query, #099 python_sandbox) and older open P1s (#015/#053 and others) because their suggested fixes live in dept-owned app dirs (net/fs/dev) or gate-owned `apps/_lib/` — the fix dept may not touch those. #078 is the oldest open issue whose fix is entirely in core (runner), within the fix dept's remit.
- Observed: `python3 tests/sim_observe.py` completed (exit 0). `#042 parity: sim_rows=6 runner_rows=6 payload_keys_match=True` with the valid `wait(0.25)` row identical on both paths; `#044 wait(0) -> types=['error','context']` on the simulator. Focused side-by-side observation (runner `_handle_commands_in_order` vs simulator `_dispatch`) showed identical results for duration `0`, `-1.5`, missing, `"abc"`, `None` (both `{"error": "duration must be a positive number"}`; runner `wait_s=None`) and `0.25` (both `{"status":"finished_waiting","duration_seconds":0.25}`; runner `wait_s=0.25`).
- Commit: `fix: #078 reject non-positive wait in runner (simulator parity)` on build/fix.
