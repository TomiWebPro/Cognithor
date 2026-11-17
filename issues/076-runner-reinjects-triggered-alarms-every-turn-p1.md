# [P1] `AgentRunner` re-injects all unacknowledged triggered alarms into context every turn

- Status: open
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `core/agent/runner.py:54-95` (`run` alarm collection and notification prepend)
  - `core/time/alarm_service.py:103-157` (`check_alarms`, `get_triggered_alarms`, `acknowledge_alarm`)

## Problem
On every `AgentRunner.run()` call, production collects both newly triggered alarms and all previously triggered-but-unacknowledged alarms, then prepends a `[Alarm Ringing!]` block to the prompt context:

```python
triggered_alarms = []
if self.alarm_svc is not None:
    fresh = self.alarm_svc.check_alarms(agent_id)
    previous = self.alarm_svc.get_triggered_alarms(agent_id)
    seen = set()
    for a in fresh + previous:
        if a["id"] not in seen:
            seen.add(a["id"])
            triggered_alarms.append(a)

alarm_notification = ""
if triggered_alarms:
    alarm_lines = ["[Alarm Ringing!]"]
    for a in triggered_alarms:
        msg = a.get("message", "") or "(no message)"
        alarm_lines.append(f"  {msg} (id={a['id']})")
    ...
    alarm_notification = "\n".join(alarm_lines)

if alarm_notification:
    ctx = alarm_notification + "\n\n" + ctx if ctx else alarm_notification
```

`get_triggered_alarms` returns all `agent_alarms` rows with `triggered = 1` until `acknowledge_alarm` deletes them (`core/time/alarm_service.py:140-157,128-138`). If an agent delays acknowledgement (or misses it), the same alarm(s) are re-announced at the top of the rebuilt context on every subsequent turn.

## Why it matters (vision link)
VISION.md: "context is rebuilt every turn..." and "Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Repeating identical ringing-alarm banners every turn consumes prompt budget continuously, can crowd out useful state, and degrades agent performance until manual/explicit acknowledgement occurs.

## Suggested fix
One-session production fix (keep alerting behavior clear, reduce per-turn duplication):
1. In `core/agent/runner.py:run`, prepend the `[Alarm Ringing!]` notification only for `fresh` alarms returned by `check_alarms(...)` in the current run. Do not re-prepend all `previous` triggered alarms on every turn.
2. Preserve visibility of outstanding triggered alarms without per-turn banner spam: e.g. rely on the existing time/alarm tab interface or triggered-alarm state to surface pending acknowledgements, and/or include a single compact reminder line only when `fresh` is empty but `previous` exists (guarded so it does not repeat unboundedly in a wasteful form).
3. Keep `acknowledge_alarm` semantics and alarm persistence unchanged (`triggered` rows remain until acknowledged).
4. Verify by manually observing a run flow (scripted runner path or simulator-equivalent state) where a triggered alarm that is not immediately acknowledged does not cause the same full ringing banner to be re-injected on every subsequent turn, while a newly triggered alarm still produces an immediate ringing notification.

## Builder notes
(leave empty; builder fills in what it did + commit)
