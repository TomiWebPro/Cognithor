# [P0] Simulator startup consumes due alarms before the first dispatch, downgrading the first turn's banner and saved context

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - `sim_agent_service/simulator.py:1196-1208` — `simulation_main()` builds the initial session panel and calls `collect_alarm_notification(...)` at `:1207`
  - `sim_agent_service/simulator.py:217-218` — `_context()` persists that banner-decorated context into `agent.last_context`
  - `sim_agent_service/simulator.py:1232` — the first user command calls `_dispatch(...)` with no banner argument
  - `sim_agent_service/simulator.py:396-401` — `_dispatch` has no parameter to receive an already-collected banner
  - `sim_agent_service/simulator.py:440` — the first `_dispatch` calls `collect_alarm_notification` again
  - `sim_agent_service/simulator.py:442-453` — `_ctx()` uses that second result for every context emitted in the first turn; `:452` saves it via `_context`
  - `core/agent/runner.py:135,145-149,222-228` — production collects exactly once and reuses the same full banner for the prompt and both saved-context writes
  - `core/time/alarm_service.py:72-93` — `collect_alarm_notification` is stateful (`:82` calls `check_alarms`)
  - `core/time/alarm_service.py:152-173` — `check_alarms` flips `triggered = 1` at `:162-165`
  - `core/time/alarm_service.py:47-69` — full multi-line `[Alarm Ringing!]` branch (`:47-59`) vs one-line `[Alarms awaiting acknowledgement: …]` branch (`:60-68`)

## Problem

`collect_alarm_notification()` consumes the alarms it reports: `check_alarms()`
selects rows where `triggered = 0` and immediately sets `triggered = 1`
(`alarm_service.py:152-173`). The simulator calls it once to render the initial
session panel and then again in the first `_dispatch`:

```python
# sim_agent_service/simulator.py:1207 — startup panel (full banner, consumes the alarm)
alarm_notification=collect_alarm_notification(services.get("alarm_svc"), agent_id),

# sim_agent_service/simulator.py:440 — first submitted command (alarm is now "previous")
alarm_notification = collect_alarm_notification(alarm_svc, agent_id)
```

When an alarm is already due at simulator startup (a persisted alarm whose time
has passed, or one that fired between sessions), the startup call marks it
`triggered = 1`. The first `_dispatch` then finds it only in
`get_triggered_alarm_ids()` (`alarm_service.py:87-92`), so the shared builder
takes the compact `previous` branch and returns
`[Alarms awaiting acknowledgement: <id>] — acknowledge with {...}` instead of
the full `[Alarm Ringing!]` block with the message and copyable acknowledge
affordance. `_ctx()` emits that weaker string for the first turn and `_context()`
persists it at `:217-218`, so `agent.last_context` no longer matches production.

Production does not double-collect: `AgentRunner.run()` calls the collector once
(`runner.py:135`), prepends the result to the delivered prompt (`:145-146`), and
saves that same full banner both before (`:148-149`) and after (`:222-228`) the
turn's commands. With identical DB state and an identical first command, the
simulated human and the production agent therefore see — and store — different
worlds. This is the same defect class as the fixed #207 (double collection on
the plain-input path), but at a third call site: `simulation_main()`'s startup
panel. #207's fix added a pass-through to `_handle_input` and cannot reach this
one. Neither #301 (the 1-second scheduler daemon, affecting both paths) nor
#289 (no-context branches inside a single dispatch) nor #248 (in-turn
acknowledge) identifies this startup → first-dispatch double collection, and
fixing those would not remove the simulator-only second consume.

## Why it matters (vision link)

`agent.md:38-42` is binding: "`_dispatch` must always accept exactly what
production `AgentRunner` accepts … Any drift breaks a human's ability to step
into the agent's shoes — treat that as a P0 bug." `VISION.md:32` lists simulator
vs production `AgentRunner` divergence as a first-class audit lens, and
`VISION.md:22-23` requires a human to be able to step into the agent's shoes via
the simulator. Alarm firing is the time-cognition event itself (`agent.md:23`,
`VISION.md:6-8`); rehearsing a first turn that shows only a bare ID reminder —
and persisting that downgraded context — teaches the human a state the
production agent never has. `VISION.md:24-25`: the wrong string is then paid for
again on every rebuilt turn.

## Suggested fix

Make alarm collection once-per-turn on the simulator path, without removing the
initial banner (that would regress done #116):

1. Add `alarm_notification: Optional[str] = None` to `_dispatch`'s signature
   (`simulator.py:396-401`). At `:440`, use
   `alarm_notification if alarm_notification is not None else collect_alarm_notification(alarm_svc, agent_id)`.
2. Pass the value already collected for the startup panel at `:1207` into the
   first `_dispatch` call at `:1232` only; leave later calls collecting normally.
   The equivalent alternative is to render the startup panel with a
   non-consuming read (build the banner from `get_triggered_alarm_ids()` /
   `count_triggered_alarms()` without `check_alarms()`), leaving the alarm fresh
   for the first dispatch.
3. Keep `build_alarm_notification` / `collect_alarm_notification` as the single
   shared source of truth (`alarm_service.py:29-93`) and keep `_context`'s
   `alarm_notification=` wiring unchanged, so the fix composes with #301.
4. No core edit is needed — the extra consumer is simulator-only. Observe per
   Testing rule 1: with an alarm already due at `python -m cli_service.server -s`
   startup, read the session panel and the context emitted by the first command
   side by side; both must show the full `[Alarm Ringing!]` message and
   acknowledge affordance, with no `[Alarms awaiting acknowledgement: …]` line
   for the same alarm, and `agent.last_context` must match. Then run
   `python3 tests/sim_observe.py` and read the full output.

## Builder notes

Simulator-only change, as suggested. `_dispatch` gained
`alarm_notification: Optional[str] = None`; when it is `None` the existing
`collect_alarm_notification(alarm_svc, agent_id)` call runs unchanged, otherwise
the supplied banner is reused. `simulation_main` now collects the banner once
into `startup_alarm`, renders the startup panel with it, and passes
`pending_alarm_banner = startup_alarm or None` to the **first** dispatch only,
clearing it afterwards so later turns collect normally. When no alarm was due at
startup the value is `None`, so an alarm that becomes due before the first
command is still collected. `build_alarm_notification` /
`collect_alarm_notification` remain the single shared source of truth and
`_context`'s `alarm_notification=` wiring is unchanged.

Evidence: with an already-due persisted alarm, the startup panel and the first
dispatched `context` both carry the full `[Alarm Ringing!]` block with the
message and no `[Alarms awaiting acknowledgement: …]` line; the saved
`last_context` matches the runner control (`AgentRunner.run()` saved context).
A later turn (no banner passed) collects on its own and shows the compact
reminder, exactly like production's next run.

Regression test: `tests/test_core_alarm_startup_banner_reuse_fix.py`
(first-turn reuse + second-turn collect + runner control + default caller;
`pytest -q` 6 passed with the updated baseline).
Commit: `fix: 484 reuse the startup alarm banner in the first dispatch` (this
commit; `git log --grep 'fix: 484'`).
