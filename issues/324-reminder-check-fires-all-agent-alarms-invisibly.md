# [P2] `reminder.check` fires every due agent alarm mid-turn but reports only its own — banners consumed invisibly

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/reminder/handler.py:230-248` — `_check_reminders`; offending call at `:235` `fired_fresh = ctx.check_due_alarms(agent_id)`, filtered to `[reminder]`-tagged rows only at `:236-237`
  - `core/app/app_manager.py:386-389` — `check_due_alarms` delegates straight to `alarm_svc.check_alarms`
  - `core/time/alarm_service.py:126-147` — `check_alarms` flips `triggered = 1` for **all** due alarms of the agent, not just reminders
  - `core/time/alarm_service.py:51-67` — `collect_alarm_notification` treats `check_alarms()` as the authoritative "fresh" source; non-fresh triggered alarms become the compact "awaiting acknowledgement: <bare id>" form (`:45-47`)
  - Canonical collectors: `core/agent/runner.py:119`, `sim_agent_service/simulator.py:406`
  - Contrast: open #301 names only the background `AlarmScheduler` daemon as the banner stealer, not this app-driven path

## Problem

An app's `execute()` performs an agent-wide, stateful core alarm dispatch mid-turn:

```python
# apps/reminder/handler.py:235-237
fired_fresh = ctx.check_due_alarms(agent_id)
fresh_ids = {str(a["id"]) for a in fired_fresh
             if str(a.get("message") or "").startswith(_REMINDER_TAG)}
```

`check_due_alarms` → `AlarmService.check_alarms()` marks **every** due alarm for the agent as `triggered = 1`, including plain `set_alarm` alarms and `[cron:…]` mirror alarms. But `reminder` reports only its own tagged subset (`:236-237`) and opens "Due:" tabs only for those (`:275-280`). The runner/simulator already collected the canonical `[Alarm Ringing!]` banner at turn start (`runner.py:119`, `simulator.py:406`). By consuming the `triggered` transition mid-turn, this app permanently downgrades those other alarms to the one-line "awaiting acknowledgement: <bare id>" form — their messages and acknowledge affordance are never shown. No tab, past action, or result reports that the app fired other alarms, so a human stepping through the simulator cannot observe the side effect.

## Why it matters (vision link)

VISION.md:35-36 flags "anything a human can't observe via the simulator" as a vision break; VISION.md:7 says "Time is cognition here, not external cron" — here an app has become a second, hidden alarm dispatcher. VISION.md:12-13 (extension-only growth) and agent.md:20/23 (state is tabs; `[Alarm Ringing!]` prepends context) put alarm firing in the shared built-in collector, not in an app's `execute()`.

## Suggested fix

1. Delete the `ctx.check_due_alarms(agent_id)` call at `apps/reminder/handler.py:235` and derive `fired` solely from the read-only `ctx.get_triggered_alarms(agent_id)` rows already fetched at `:241-250`. `fired_at` then falls back to `_by_due(r)` for all rows, which is already the existing behaviour for daemon-fired reminders.
2. Leave the core API intact for other callers; optionally mark `AppHandlerContext.check_due_alarms` as internal-only so another app cannot repeat the pattern (the only unavoidable core touch, if desired).
3. Verify by observation (not assertion): set one plain `set_alarm` and one reminder due at the same agent time, run `reminder.check` in the simulator before the next turn, then READ the next context — both must appear as full `[Alarm Ringing!]` entries with messages and acknowledge hints.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

