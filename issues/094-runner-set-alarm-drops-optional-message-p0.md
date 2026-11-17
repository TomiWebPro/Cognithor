# [P0] Production `AgentRunner` drops `set_alarm` commands that omit optional `message` (drift from simulator)

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #094)
- App/core paths:
  - `core/agent/runner.py:313-327` (`_handle_commands_in_order`, `set_alarm` branch — requires `message is not None`)
  - `core/agent/runner.py:577-591` (legacy `_handle_alarm_wait_commands`, same requirement — see issue #068)
  - `sim_agent_service/simulator.py:738-759` (`_dispatch` `set_alarm` branch — `message` defaults to `""`)

## Problem

The two protocol implementations disagree on whether `set_alarm.message` is optional.

Production runner (`core/agent/runner.py:313-316`):

```python
elif command == "set_alarm" and self.alarm_svc is not None:
    alarm_time = cmd_obj.get("time")
    message = cmd_obj.get("message")
    if alarm_time is not None and message is not None:
        ...
```

Simulator (`sim_agent_service/simulator.py:743-750`):

```python
alarm_time = item.get("time", "")
message = item.get("message", "")
time_type = item.get("time_type", "agent")
if not alarm_time:
    err = {"error": "time required for set_alarm"}
    ...
else:
    alarm_id = alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
```

A valid alarm command with a time but no message, e.g.

```json
{"command": "set_alarm", "time": "2026-11-18T09:00:00"}
```

sets an alarm in the simulator (empty message is fine — the ringing banner renders `"(no message)"`), but in production `message` is `None`, the `if` guard fails, the command is **not** marked consumed, and the JSON block is left in the response text with **no alarm created and no error logged**. The agent believes it scheduled a wake-up; the harness silently does nothing. This is acceptance drift, not just output-shape drift: the runner and simulator accept different command payloads.

## Why it matters (vision link)

`agent.md` Testing rules #3: "`_dispatch` must always accept exactly what production `AgentRunner` accepts ... treat that as a P0 bug." Alarms are the harness's time/cognition primitive (`VISION.md`: "Time is simulated ... Alarms + 1s AlarmScheduler wake agents"). A silently dropped alarm makes simulator observation untrustworthy and breaks scheduled agent behavior. Distinct from #025 (key-order regex drift, now refactored) and #037 (wait_until time semantics): those fixed parsing/clock issues, not this required-field mismatch which survives in the refactored `set_alarm` branch.

## Suggested fix

One session, core protocol file (`core/agent/runner.py` — core change unavoidable here, but no new subsystem):

1. In `_handle_commands_in_order`'s `set_alarm` branch, make `message` optional exactly as in the simulator: `message = str(cmd_obj.get("message", "") or "")`, keep `time` required, and clamp `message` to a sane length (e.g. 500 chars) so a long model echo cannot bloat the alarm row. Apply the same normalization to the legacy `_handle_alarm_wait_commands` branch (or delete it per #068).
2. Mirror the simulator's validation: reject empty/missing `time` with an observable warning, keep `time_type` default `agent` and the existing validation.
3. (Inventive, nobody asked for) Extract a tiny shared command-normalization helper in `apps/_lib/` (e.g. `apps/_lib/commands.py::normalize_alarm(time, message, time_type)`) and import it from both `runner.py` and `simulator.py` — the runner already imports `apps._lib.output`, so this is an extension-only precedent. One function then defines the accepted `set_alarm` payload for both paths, preventing the next default-value drift (also advances #067's shared-parser goal for one command).
4. Observe via `python main.py -s`: send `{"command":"set_alarm","time":"<future ISO>"}` with no message in the simulator and confirm a ringing alarm with `(no message)`; then drive the same object through `AgentRunner._handle_commands_in_order` and confirm an alarm row is created (no leftover JSON in the returned response).

## Builder notes
Fixed in `core/agent/runner.py` (core change as the issue notes; no new subsystem). In both `_handle_commands_in_order` and the legacy `_handle_alarm_wait_commands` `set_alarm` branches: `message` is now optional exactly as in the simulator — `message = str(cmd_obj.get("message", "") or "")[:500]` (empty default, clamped to 500 chars); `time` is required, and a missing/empty time now emits an observable warning `set_alarm without a time (command ignored)` instead of silently swallowing the block. `time_type` default `agent` and validation unchanged. Kept all existing logging/return semantics.

Skipped step 3 (shared `apps/_lib/commands.py::normalize_alarm` helper): `apps/_lib/` is gate-owned (SOLE editor, COORDINATION.md) and builders are forbidden to edit it. Applied the same tiny normalization inline in both branches instead. (Also marked "(Inventive, nobody asked for)" in the issue.)

Did NOT work older P0s #088 (net-owned `apps/fetch_url/handler.py`) and #095 (fs-owned `apps/sqlite_query/handler.py`) — their fixes live entirely in dept-owned app dirs, forbidden by the hard single-writer rule. #094 is the oldest open P0 within the fix dept's mandate (code outside dept-owned app dirs).

Observation (`python3 tests/sim_observe.py`): full session healthy, harness answers all commands, no crash. Targeted runner observation: no-message `{"command":"set_alarm","time":"2099-01-01T09:00:00"}` → alarm row created with `message=''`, JSON consumed (remaining response `'Sure, I will wake up.'`); missing-time block → no alarm created, warning logged, block left visible; legacy branch identical (alarm created, `message=''`, block consumed); 900-char message stored clamped to 500. Matches simulator acceptance.

Note (out of scope): legacy `_handle_alarm_wait_commands` has a pre-existing infinite-loop when the JSON block is the entire response (`response = stripped if stripped else response`, line ~650) — left untouched (issue #068 targets deleting that dead branch).
