# [P0] Simulator acknowledge_alarm crashes on missing/not-found alarm (UnboundLocalError)

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #manual)
- App/core paths: `sim_agent_service/simulator.py:756-773`; production comparison `core/agent/runner.py:328-334`

## Problem
In simulator dispatch, `acknowledge_alarm` initializes/assigns `result` only on successful acknowledgement, but unconditionally references it when recording past actions if `past_actions_svc` is set.

```python
# sim_agent_service/simulator.py
elif command in ("acknowledge_alarm",):
    ...
    else:
        alarm_id = item.get("alarm_id", "")
        if not alarm_id:
            err = {"error": "alarm_id required"}
            results.append({"type": "error", "data": err})
        elif alarm_svc.acknowledge_alarm(alarm_id):
            result = {"success": True, "alarm_id": alarm_id, "status": "acknowledged"}
            results.append({"type": "result", "command": "acknowledge_alarm", "data": result})
        else:
            err = {"error": f"Alarm '{alarm_id}' not found"}
            results.append({"type": "error", "data": err})
        if past_actions_svc:
            past_actions_svc.record_action(agent_id, "assistant", json.dumps(result if result.get("success") else err), time_svc=time_svc)
        results.append({"type": "context", "content": _ctx()})
```

When `alarm_id` is missing/empty or acknowledgement fails (not found), `result` is never defined, so the PA-recording line raises `UnboundLocalError` and aborts dispatch instead of returning an observable error result/context. Production runner records/logs differently and does not crash on this path (`core/agent/runner.py:328-334`).

## Why it matters (vision link)
Violates VISION/agent.md binding rule: "The simulator is the contract... treat that as a P0 bug" and "a human must always be able to step into the agent's shoes." A simulator crash on a normal failure case makes alarm behavior unobservable and blocks human-driven testing of agent recovery paths.

## Suggested fix
- Initialize `result = None` (and/or track success explicitly) in the `acknowledge_alarm` branch before conditionals.
- Record PA content from the actual outcome object: success -> `result`, otherwise -> `err`; guard against missing `err` defensively.
- Optionally align emitted result/error structure and summary fields with production semantics where practical, but prioritize removing the crash and preserving observable error output.

## Builder notes
- Fixed simulator `acknowledge_alarm` dispatch in `sim_agent_service/simulator.py` to initialize outcome vars (`result`/`err`), append error results for missing `alarm_id` and not-found alarms without crashing, record past action from the actual outcome payload, and emit context consistently (including unavailable alarm service path).
- Observed: `python3 tests/sim_observe.py` completed successfully (read full session output as agent). Additionally drove simulator dispatch via `tests.app_check` temp harness: `{"command":"acknowledge_alarm"}` and `{"command":"acknowledge_alarm","alarm_id":"nope123"}` both returned observable error+context with no `UnboundLocalError`, and a batch `[acknowledge_alarm, tabs]` continued processing (tabs result returned). No commit created in this run.
