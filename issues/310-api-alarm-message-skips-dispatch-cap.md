# [P1] REST `POST /agents/{id}/alarms` skips the 500-char alarm-message cap both dispatch paths enforce

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/routers/alarms_router.py:46-54` — `message = payload.get("message", "")` forwarded raw to `alarm_svc.set_alarm(...)`; no type check, no length clamp, no `time_svc`
  - `core/agent/runner.py:555` — production dispatch clamps `message = str(cmd_obj.get("message", "") or "")[:500]`
  - `sim_agent_service/simulator.py:44,913-915` — simulator clamps with `MAX_ALARM_MESSAGE_CHARS = 500`
  - `core/time/alarm_service.py:91-124` — `set_alarm` persists `message` verbatim (no cap at the authoritative layer)
  - `core/time/alarm_service.py:32-39` — `build_alarm_notification` renders each fresh message in full into the prompt
  - `core/time/time_handler.py:10-11,75-85` — the `__time__` tab caps the same messages at 80 chars, showing the intended bound

## Problem

The two agent-facing command paths bound the alarm message; the REST write path does not:

```python
# core/agent/runner.py:555
message = str(cmd_obj.get("message", "") or "")[:500]
# sim_agent_service/simulator.py:913-915
message = _normalize_alarm_message(item.get("message", ""))
if isinstance(message, str):
    message = message[:MAX_ALARM_MESSAGE_CHARS]
# api_service/routers/alarms_router.py:49-51
message = payload.get("message", "")
alarm_id = alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
```

`AlarmService.set_alarm` has no bound of its own (`alarm_service.py:119-123` binds the value straight into `agent_alarms.message`). So any JWT holder can `POST` a multi-megabyte `message` (or a list/dict, which is bound as a Python repr) that neither dispatch path could ever create. Once the alarm fires, `build_alarm_notification` prepends that string verbatim to the agent's prompt and to the saved turn context (`core/agent/runner.py:119,129-133`). The per-agent `__time__` tab happens to cap it at 80 chars, but the ringing banner does not — open #204 documents the uncapped banner and would fix the *renderer*, not this input bypass.

This is not covered by #102/#148 (both done: they clamp the **dispatch** paths), nor by #204 (open: **banner rendering**), nor by #198 (generic `/settings` arbitrary-key write). It is a distinct call site that feeds the same bounded resource.

## Why it matters (vision link)

`VISION.md:27` — "Safe by default: … timeouts enforced, confirmations honored, no secrets in code", and `VISION.md:8` makes JWT the security boundary. `VISION.md:24-25` — context is rebuilt every turn, so an unbounded string injected through the API is paid on every subsequent rebuild until the alarm is acknowledged. `VISION.md:33` — "Waste: … untruncated listings, duplicate context."

## Suggested fix

Small, frozen-`api_service`/`core` change (same unavoidable-core exception already used by #108/#153/#198), one session:

1. In `alarms_router.create_alarm`, coerce with `str(message or "")[:500]` and normalise `time_type` to `"agent"`/`"real"` (use the shared normalizer from `core/agent/command_input.py`) before calling `set_alarm`, mirroring the runner exactly.
2. Better: move the 500-char clamp into `AlarmService.set_alarm` (`:91-124`) so every writer — dispatch, simulator, REST, and the `ctx.set_alarm` app accessor at `core/app/app_manager.py:363-369` — is bounded at one authoritative point, then drop the duplicate caller-side clamps. Pick one contract and apply it to all writers so there is no drift.
3. Verify by observation: create a long-message alarm through both the REST route and a dispatch `set_alarm` in the simulator, advance the clock, and read the ringing banner plus saved context — both must show the same clamped text. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

