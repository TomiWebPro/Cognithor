# [P0] Simulator `wait_until` can crash on invalid input due to unbound variables

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `sim_agent_service/simulator.py:714-736`

## Problem
The simulator's `wait_until` branch records past actions using variables that are not always initialized:

```python
elif command in ("wait_until",):
    target = item.get("time", "")
    if not target:
        err = {"error": "time required for wait_until"}
        results.append({"type": "error", "data": err})
    else:
        try:
            ...
            diff = (target_dt - now).total_seconds()
            if diff > 0:
                result = {...}
                results.append(...)
            else:
                err = {"error": "Target time is in the past"}
                results.append(...)
        except Exception:
            err = {"error": f"Invalid time format: {target}"}
            results.append(...)
        if past_actions_svc:
            past_actions_svc.record_action(agent_id, "assistant", json.dumps(result if diff > 0 else err), time_svc=time_svc)
```

- If `time` is missing, `diff`/`result` are never set and no past-action record is written (inconsistent with other command errors).
- If parsing raises (invalid format), `diff` is never set; the final `diff > 0` check raises `UnboundLocalError`, aborting dispatch and breaking the simulator session.
- Even when `diff <= 0`, `result` is undefined but avoided only because the condition is false; the logic is fragile and diverges from `AgentRunner`'s handling (`core/agent/runner.py:345-364` strips/records wait commands differently and does not crash on bad input).

## Why it matters (vision link)
VISION.md/testing rules: "Every app human-drivable through the simulator..." and simulator/runner parity is the contract. A malformed `wait_until` must produce an observable error, not crash the human-simulation loop.

## Suggested fix
In one session, make simulator `wait_until` handling robust and consistent:
1. Initialize state explicitly (e.g. `payload = None; diff = None`) and always set `payload` to either the success result or the error object in every branch (including missing `time`).
2. Guard past-action recording on `past_actions_svc` and `payload is not None` (and decide whether to also emit context like other commands for consistency with runner semantics).
3. Keep behavior observable: return the same error shapes but never raise from unbound locals. Smoke-test via `python main.py -s` / `tests/sim_observe.py` style scripted dispatch for missing, invalid, past, and future times.

## Builder notes
- Fixed `sim_agent_service/simulator.py` `wait_until` dispatch to initialize `payload`/`is_error` explicitly and set a payload in every branch (missing time, invalid format, past time, future time). Errors now always append `{"type":"error","data":...}`; success appends `{"type":"result","command":"wait_until",...}`. Past-action recording is guarded on `past_actions_svc and payload is not None` with `json.dumps(payload)`, eliminating the unbound `diff/result` crash path.
- Observed: `python3 tests/sim_observe.py` completed (full scripted human-simulation session, all existing app smokes/context/close/garbage flows OK). Targeted simulator dispatch observe for `wait_until` via `app_check.dispatch`: `{"command":"wait_until"}` -> `error: time required for wait_until`; `time:"not-a-time"` -> `error: Invalid time format`; `time:"2000-01-01T00:00:00Z"` -> `error: Target time is in the past`; `time:"2099-01-01T00:00:00Z"` -> `result: finished_waiting` with `duration_seconds`/`until` (no crash).
- No queue item taken (open P0 issue existed). No commit created in this run.
