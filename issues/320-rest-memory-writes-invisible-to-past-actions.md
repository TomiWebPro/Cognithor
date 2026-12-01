# [P2] REST writes into notes/diary/alarms leave no trace in the agent's `__past_actions__` world

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/routers/notes_router.py:63` (`create_note`), `:105` (`update_note`), `:120` (`delete_note`), `:137` (`extend_note`).
  - `api_service/routers/diary_router.py:35` (`append_diary`).
  - `api_service/routers/alarms_router.py:51` (`set_alarm`).
  - `grep -rn "record_action" api_service/` returns **zero** writes; the only API references are read-only runtime inspection in `agents_router.py:36,43,125-127`.
  - Contrast the two agent-facing writers: `core/agent/runner.py:487-500` (diary), `:386-480` (notes), `:548-573` (alarms) each record a past action (notes/alarms via `_record_command_outcome` at `:260-272`); `sim_agent_service/simulator.py:861-880,703-743,900-930` mirror them.
  - `core/past_action/handler.py` / `__past_actions__` — the rolling tier a human reads to see why state changed.

## Problem

State can be mutated through the JWT-authenticated REST API without producing any past action:

```python
# api_service/routers/notes_router.py:63
note_id = notes_manager.create_note(agent_id, title=title, content=content, ...)
# api_service/routers/diary_router.py:35
result = diary_svc.append_diary(agent_id, content)
# api_service/routers/alarms_router.py:51
alarm_id = alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
# ...and no record_action(...) call anywhere in api_service/
```

The equivalent brace commands do record a compact assistant action (e.g. `runner.py:496-499` records `{"success", "date", "type", "past_action_summary"}` with `app_id="__diary__"`), and the simulator does the same. So a human driving `python -m cli_service.server -s` sees a note appear in `__notes__`, a diary line in `__diary__`, or an `[Alarm Ringing!]` banner prepended to the prompt — with **no cause line** in `__past_actions__` and no command they could have issued to produce it. The mutation is real but unobservable and unreproducible in the simulator's rebuilt world.

This is distinct from the already-filed parity work: #052/#074/#164 fixed recording *within and between* the two dispatch paths, #310 fixes an unrelated missing *cap* on the same REST alarm route, and #315 fixes REST *preview* reads. No issue covers the REST writes themselves being absent from the audit tier.

## Why it matters (vision link)

`VISION.md:22` — "a human must always be able to step into the agent's shoes"; a state change with no observable cause cannot be stepped through. `VISION.md:24-25` — the world is rebuilt from tabs every turn, so `__past_actions__` is the authoritative record of *why* the world looks as it does. `VISION.md:35-36` — "vision breaks: anything a human can't observe via the simulator" is explicitly the auditor's lens. A fix that funnels external writes through the same compact past-action payload as dispatch is app-shaped in spirit and keeps the tab world complete.

## Suggested fix

Frozen-`api_service` exception (as used by #310/#319), one session: `app.state.past_actions_svc` already exists (`api_service/main.py:71`), so add it as a dependency to the three routers and emit one compact `record_action(agent_id, "assistant", json.dumps({"type": "...", ...}), app_id=..., time_svc=request.app.state.time_svc)` per successful write, mirroring the payload shape at `runner.py:496-499` (no full note/diary content, keep it bounded). Better long-term: route these mutations through one shared writer used by dispatch, simulator, and REST so the three cannot drift again. Verify by observation: create a note via REST, open the simulator, read `__notes__` and `__past_actions__` in the rebuilt context, and confirm a single cause line explains the new note. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
