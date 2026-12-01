# [P1] Simulator consumes a due alarm on commands that emit no context; production always shows the banner

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `sim_agent_service/simulator.py:403-419` — `collect_alarm_notification` is called **eagerly** at dispatch start; the result is only consumed by the `_ctx()` closure
  - `sim_agent_service/simulator.py:1049-1083` (`help`), `:1084-1085` (`quit`/`exit`), `:1086-1092` (unknown command), `:662-690` (config errors), `:704-770` (note errors/no-ops), `:917-926` (`set_alarm` missing time) — branches that append a result but never call `_ctx()`
  - `core/agent/runner.py:119-133` — production collects once, then unconditionally prepends the banner to the turn context and persists it
  - `core/time/alarm_service.py:23-48` (full banner only for `fresh`, compact reminder for `previous`), `:51-67` (`collect_alarm_notification` calls stateful `check_alarms`), `:126-147` (`check_alarms` sets `triggered = 1`)
  - Distinct from #207 (double collection in plain-input `_handle_input`), #248 (stale banner after in-turn acknowledge), #116 (original total omission) and #082 (saved-context ordering)

## Problem

The simulator fires due alarms at the top of every dispatch, but several
command branches never emit a context, so the one-shot banner is thrown away:

```python
# sim_agent_service/simulator.py:403-419
alarm_notification = collect_alarm_notification(alarm_svc, agent_id)

def _ctx() -> str:
    return _context(
        agent_id, services["app_tab_mgr"],
        ...
        alarm_notification=alarm_notification,
        ...
    )
```

`collect_alarm_notification` is stateful: `check_alarms()` marks the row
`triggered = 1` (`alarm_service.py:136-139`). `build_alarm_notification()`
gives the full multi-line `[Alarm Ringing!]` block with message and copyable
acknowledge affordance only to alarms in the `fresh` list; already-triggered
alarms are downgraded to a single bare-ID reminder (`:32-47`).

The `help`, `quit`, unknown-command, config-error, note-error and missing-time
`set_alarm` branches append a result and record a past action but never call
`_ctx()`. Observed with a due alarm whose message is `WAKE-UP-MARKER`: drive
`{"command":"help"}` through `_dispatch` — the alarm flips
`triggered=False → True`, results are only `['help']`, and the next `context`
command shows just `[Alarms awaiting acknowledgement: ...]` with no message
and no acknowledge hint. The human never sees the ringing alarm the production
agent would receive on that same turn.

Production cannot lose the banner this way:

```python
# core/agent/runner.py:119-133
alarm_notification = collect_alarm_notification(self.alarm_svc, agent_id)
ctx = self._build_agent_context(agent_id, agent, max_pa)
if alarm_notification:
    ctx = alarm_notification + "\n\n" + ctx if ctx else alarm_notification
if self.agent_mgr:
    self.agent_mgr.save_agent_context(agent_id, ctx)
```

So a human rehearsing `help` in the simulator sees no alarm; the production
agent's prompt always contains the full banner. Small local models emit these
error/help forms routinely, so this is a common path, not a corner case.

## Why it matters (vision link)

agent.md:38-42 is binding: "The simulator is the contract ... must always
accept exactly what production `AgentRunner` accepts ... treat that as a P0
bug." VISION.md:32 names simulator-vs-runner drift as a first-class audit lens.
agent.md:23 says `[Alarm Ringing!]` prepends context — it is part of the
agent's world — and VISION.md:22-23 requires a human to step into that world
faithfully. Here the central time-cognition event is irreversibly downgraded
by a rehearsal command that produces no context, and the resulting compact
reminder hides the message and the acknowledge affordance.

## Suggested fix

Simulator-only, one session; keep `runner.py` unchanged:

1. Make collection lazy: remove the eager call at `simulator.py:406`, and have
   `_ctx()` call `collect_alarm_notification` on its first invocation, caching
   the result in a closure variable so all contexts in one dispatch batch
   still share the identical banner (preserving #116/#248 semantics).
2. Any branch that emits no context then leaves the alarm un-fired until a
   context is actually shown, matching production's "one collection, always
   prepended to the delivered context" rule.
3. Keep the shared `core/time/alarm_service.py` builder as the single source
   of truth; do not build a second banner string in the simulator.

Observe, don't assert: seed a due alarm with a message, submit `help`, then
`context` in `python -m cli_service.server -s`. The full `[Alarm Ringing!]`
block with the message and acknowledge hint must appear exactly once on the
later context, with no compact `[Alarms awaiting acknowledgement: ...]` line
for the same alarm first. Repeat with `quit`-like unknown commands and a
`set_alarm` missing-time error.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

