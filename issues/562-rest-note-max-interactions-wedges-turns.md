# [P1] REST note writes persist an unvalidated `max_interactions`, permanently wedging every agent turn on both dispatch paths

- Status: done
- Area: security
- Found: 2026-11-30 by cognithor-audit (run #audit-2026-11-30)
- App/core paths:
  - `api_service/routers/notes_router.py:60-63` (`create_note`) and `:133-137` (`extend_note`) — `max_interactions = payload.get("max_interactions", 10)` passed straight to the manager
  - `core/notes/notes_handler.py:57-72` (`create_note`) and `:136-150` (`extend_note`) — bind the raw value into the `INTEGER` column; `:181` (`_check_and_delete_expired`) and `:252` (`NoteTabHandler.generate_interface`) `int()` it unguarded
  - `core/app/app_manager.py:1029-1055` (`sync_notes_tabs`) auto-opens a `__note__` tab for every stored note; `:1137-1144` (`get_agent_context`) calls it then `refresh_interfaces()` with no per-tab guard; `:551-566` (`_generate_interface`) calls the handler with no try/except
  - Contrast: `api_service/routers/agents_router.py:210-220,243-256` int-coerces `context_window` / `max_past_actions` from the same REST payload and returns 422 on bad input. Only the notes control plane lacks this validation.

## Problem

The two command dispatch paths int-coerce `max_interactions` (done #137: `core/agent/runner.py:440-444,499-504`, `sim_agent_service/simulator.py:754-758,825-833`). The third control plane — REST — was never hardened. Both note-write routes accept any JSON value and bind it raw:

```python
# api_service/routers/notes_router.py:62
max_interactions = payload.get("max_interactions", 10)
note_id = notes_manager.create_note(agent_id, ..., max_interactions=max_interactions)
# :136-137
max_interactions = payload.get("max_interactions", 10)
notes_manager.extend_note(note_id, max_interactions=max_interactions, agent_id=agent_id)
```

SQLite `INTEGER` affinity keeps a non-numeric string as `TEXT` rather than rejecting it, so a single `POST /agents/{id}/notes` or `POST /notes/{id}/extend` with `{"max_interactions": "oops"}` from any JWT holder poisons the row permanently. The render and expiry readers then detonate on every subsequent context build:

```python
# core/notes/notes_handler.py:252 (and :181)
max_int = int(row["max_interactions"] or 10)   # ValueError on "oops"
```

Observed on current `main` (temp DBs, `make_services` + `NotesManager.create_note(max_interactions="oops")`, then one `get_agent_context` rebuild):

```
stored max_interactions repr: 'oops'  (python type str)
CONTEXT CRASH: ValueError invalid literal for int() with base 10: 'oops'
RENDER CRASH: ValueError invalid literal for int() with base 10: 'oops'
```

Because `sync_notes_tabs()` opens a tab for *every* note and `get_agent_context()` has no per-tab guard, the `ValueError` escapes on every rebuild in **both** `AgentRunner.run()` and the simulator's `_ctx()`. The turn dies before any command can be dispatched, so the agent cannot recover with `delete_note` — an unobservable, unrecoverable loop. A quieter variant: a negative integer makes `count >= max_int` true at `notes_handler.py:183` and silently deletes the note on the next turn.

This is **not** a duplicate of #137 (that fixed only the two command paths and is `done`; REST was never touched), #258 (that covers *unbounded numeric* values / bloat and names this router only for clamping — it does not name the non-numeric `int()` crash or the turn-loop wedge), or #294 (corrupt `__note__` *tab params*, not the `agent_notes` column).

## Why it matters (vision link)

VISION.md:26-27 "Safe by default" and :31 (security lens): one unauthenticated-as-anyone REST request permanently disables an agent for every caller. VISION.md:22-23 "a human must always be able to step into the agent's shoes": a wedged context build gives the simulator nothing to observe and no command to recover. agent.md Testing rule #3 makes the simulator the contract — the command paths were hardened for exactly this failure mode, and leaving the REST path open creates a fresh drift vector.

## Suggested fix

1. Validate at the REST boundary (`api_service/routers/notes_router.py:60-63,133-137`): int-coerce `max_interactions` and return 422 on non-integer/negative input, mirroring `agents_router.py`'s `context_window` handling and the #137 command contract. This is a router, not an app — there is no `apps/<id>` shape for it.
2. Defense in depth for already-poisoned rows: make the readers at `core/notes/notes_handler.py:181,252` tolerant (safe int with fallback 10) so a legacy bad row stops wedging turns and can be repaired through `delete_note`. Core edit is unavoidable here; these are built-in memory-tier handlers, not apps.
3. Verify by observation, not assertion (agent.md rule 1): `POST /notes/{id}/extend {"max_interactions":"oops"}` must return 422; then drive one simulator turn and one `AgentRunner` turn against a clean agent and read the rebuilt context — both must complete and render the note.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

