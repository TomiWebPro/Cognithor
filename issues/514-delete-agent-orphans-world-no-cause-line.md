# [P1] `DELETE /agents/{id}` deletes the agent but strands its whole tab/memory world with no cause line

- Status: done
- Area: vision
- Found: 2026-11-28 by cognithor-audit (run #issue-finder-2026-11-28)
- App/core paths:
  - `api_service/routers/agents_router.py:277-287` — `delete_agent` calls `agent_mgr.delete_agent()` and `uninstall_all_for_agent()` only; no `record_action` and no cleanup of agent-scoped tables.
  - `agents_service/database.py:186-191` — `delete_agent` executes only `DELETE FROM agents WHERE agent_id = ?`; there is no `ON DELETE CASCADE` anywhere in the repo (`grep -rn 'ON DELETE' agents_service core api_service` → 0 matches).
  - `apps_service/database.py:456-462` — `uninstall_all_for_agent()` deletes only the `agent_apps` rows, not tabs/notes/diary/alarms/past actions.
  - Orphaned agent-scoped tables: `core/app/app_manager.py:512-523` (`agent_open_apps`), `core/app/app_manager.py:153` (`agent_app_records`), `core/notes/notes_handler.py:29` (`agent_notes`), `core/diary/diary_service.py:41` (`agent_diary`), `core/time/alarm_service.py:104` (`agent_alarms`), `core/past_action/past_actions.py:54` (`past_actions`). `core/time/time_service.py:52` (`time_config`) is global (key/value, no `agent_id`) and is intentionally not agent-scoped.
  - `core/time/scheduler.py:71-93` — `AlarmScheduler` selects all due `agent_alarms` rows with no agent-existence check, so orphaned alarms still fire and are logged after the agent is gone.
  - `cli_service/interactive.py:618-625` — the CLI delete path repeats the same incomplete cleanup (confirmation only, no cause row).
  - `sim_agent_service/simulator.py:1146-1149` — `agents = agent_mgr.list_agents(); if not agents: print("No agents found..."); sys.exit(1)` — deleting the last agent makes the simulator unstartable.
  - `api_service/` — `grep -rn record_action api_service/` → 0 matches; no REST world mutation leaves a replayable cause row.

## Problem

`DELETE /agents/{id}` is the most destructive world mutation available, yet it
only removes the `agents` row and the `agent_apps` install records:

```python
# agents_router.py:283-287
if not agent_mgr.delete_agent(agent_id):
    raise HTTPException(status_code=404, detail="Agent not found")
if request is not None and hasattr(request.app.state, "agent_app_mgr"):
    request.app.state.agent_app_mgr.uninstall_all_for_agent(agent_id)
return {"deleted": True}
```

Observed against real temporary services: before deletion the doomed agent
had one `agent_open_apps` row, one `agent_notes` row, one `agent_alarms` row and
one `past_actions` row; after deletion `list_agents()` = 0 but all four tables
still hold a row for the deleted ID. Both the REST route and the interactive
CLI (`interactive.py:618-625`) leave the same residue. Consequences:

1. The deleted world is not actually gone. Orphaned `agent_alarms` rows still
   fire in `AlarmScheduler._tick()` (`scheduler.py:71-93`) and are logged
   (`get_agent()` returns `None`, so no wake happens) — a live background
   effect from an agent that no longer exists. Notes, diary, open tabs and
   past actions accumulate unbounded under dead IDs, and any reuse of an ID
   would resurrect the old world.
2. There is no cause line. `api_service/` never calls `record_action`, so a
   human stepping through the simulator cannot see *why* the world changed,
   replay it, or observe the deletion at all.
3. Deleting the last agent makes the simulator refuse to start
   (`simulator.py:1146-1149`), so the human cannot even inspect the aftermath.

## Why it matters (vision link)

`VISION.md:4-5`: an agent's whole world is its open tabs, rebuilt from
`generate_interface()`; this deletion bypasses that world entirely.
`VISION.md:22-23`: "a human must always be able to step into the agent's shoes"
— after this mutation the simulator cannot start and the deleted world cannot
be replayed. `VISION.md:35-36` makes "anything a human can't observe via the
simulator" a first-class audit lens; `VISION.md:31` requires safe-by-default,
which orphaned live alarms and unbounded dead-ID data violate. An app-shaped
fix cannot perform the row deletion from inside the agent's tab world, so this
is one of the documented frozen-core exceptions (`VISION.md:13-15`).

## Suggested fix

Frozen API/service change (unavoidable — the mutation is the route itself),
one session:

1. In `api_service/routers/agents_router.py::delete_agent`, delete every
   agent-scoped row in one transaction with the `agents` row: `agent_open_apps`,
   `agent_app_records`, `agent_notes`, `agent_diary`, `agent_alarms`,
   `past_actions` (plus the `agent_apps` rows already handled). Leave the
   global `time_config` table untouched.
   Put the cleanup in a single shared service helper so the CLI path
   (`cli_service/interactive.py:618-625`) uses the same operation.
2. Emit one bounded `__past_actions__` cause row via
   `app.state.past_actions_svc` before removal, recording the operator
   deletion as the cause (matching the #486/#497 "cause line" convention).
3. Decide and document the last-agent behavior: either let the simulator start
   with zero agents and show an empty world, or surface a clear operator
   message that a new agent must be created — do not silently `sys.exit(1)`.
4. Observe, don't assert: create an agent with a note, a tab, an alarm and a
   past action; delete it via the real API; reopen the simulator and read the
   full output — no orphaned rows remain, no alarm fires for the dead ID, and
   the cause row is visible (or explicitly documented as operator-only). Run
   `python3 tests/sim_observe.py` and read the full output.

Non-duplication: #363 targets a *running* simulator trusting a stale cached
`AgentRecord` after external deletion and fixes freshness in `_dispatch`; it
never addresses the REST route's incomplete cleanup, the missing cause row, or
the "No agents found" hard exit. #320 enumerates note/diary/alarm **writes**
and never names `DELETE /agents/{id}` or orphaned agent-scoped rows. #330 is
about REST-registered phantom apps; #492 is about global app-registry
mutations. None covers agent deletion.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
