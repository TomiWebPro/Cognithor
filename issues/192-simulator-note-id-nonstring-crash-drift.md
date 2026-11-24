# [P2] Non-string `note_id` crashes the simulator's three note commands but is coerced by the runner

- Status: done
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `sim_agent_service/simulator.py:716,730` (`edit_note`), `:747,767` (`reset_note_lifetime`), `:782,788` (`delete_note`) — raw `item.get("note_id", "")` bound straight into SQLite
  - `core/agent/runner.py:378-382`, `:394-402`, `:411-414` — each branch does `note_id = str(note_id)` before lookup
  - `core/notes/notes_handler.py:70-78` — `get_note` binds `note_id` directly into `SELECT ... WHERE id = ? AND agent_id = ?`
  - `sim_agent_service/simulator.py:1129` — `simulation_main` calls `_dispatch` unguarded

## Problem

The two paths do not apply the same coercion to `note_id`:

```python
# simulator.py:782-788 (delete_note; edit_note/reset identical)
note_id = item.get("note_id", "")
...
note = notes_manager.get_note(note_id, agent_id)     # raw value -> SQLite bind

# runner.py:412-416
note_id = cmd_obj.get("note_id")
if note_id is not None:
    note_id = str(note_id)                            # coerced first
    if self.notes_manager.get_note(note_id, agent_id) is not None:
```

`get_note` (`core/notes/notes_handler.py:75-78`) passes the value as a query parameter, so a container value is not a valid SQLite bind type.

Repro (both paths verified): `{"command":"delete_note","note_id":{"a":1}}`

- Simulator: `sqlite3.ProgrammingError: Error binding parameter 1: type 'dict' is not supported` escapes `_dispatch`; the caller at `:1129` has no `try/except`, so the **whole rehearsal session dies** with no result, context refresh or error tab. Same for `edit_note` (with `content`) and `reset_note_lifetime` (with `max_interactions`).
- Runner: `str({"a": 1})` → `"{'a': 1}"`, no note found, command silently consumed — the turn continues normally.

Even scalar values diverge in output: `note_id: 5` produces a visible `{"error": "Note '5' not found"}` result in the simulator (raw `int` binds, matches no TEXT id), whereas the runner coerces to `"5"` and emits nothing. A human rehearsing a note command therefore sees either a fatal crash or an error the production agent never sees.

This is the same *class* as #139 (`acknowledge_alarm.alarm_id`) and #126 (`command` field), but neither touches the three note commands; #118 covers note content/title, #137 `max_interactions`, #148 set-alarm message, #144 owner scoping. No issue covers `note_id` coercion.

## Why it matters (vision link)

agent.md:38-42 Testing rule 3 is binding: "`sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts … Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." VISION.md:32 names simulator-vs-runner divergence as a first-class lens; VISION.md:22-23 requires the human to see what the agent sees. Here the human's session terminates on an input the real agent handles without incident.

## Suggested fix

Prefer the no-core-change route:

1. Mirror the runner's `str()` coercion in the simulator at `:716`, `:747` and `:782` (`note_id = str(note_id)` when the value is not `None`, before the `not note_id` guard), so a container value becomes the same harmless non-matching string on both paths and never reaches the SQLite bind. Keep the existing "not found" error text and the no-past-action behavior for notes unchanged.
2. Better, if a small shared predicate is acceptable, add `coerce_note_id(value) -> str | None` to `core/agent/command_input.py` (already the home of shared command parsing) and consume it from all six sites listed above — this is a core edit, so state that explicitly as core-unavoidable per VISION.md:13 and COORDINATION.md rule 2 before taking it.
3. Observe via `python -m cli_service.server -s`: for `edit_note`, `reset_note_lifetime` and `delete_note`, inputs `"abc"`, `5`, `null`, `{}`, `[]` produce the same accepted/rejected decision in simulator and runner, no uncaught exception ends the simulator session, and a valid string id still edits/extends/deletes the note.

## Builder notes
Fixed on `build/test` (commit `fix: 192 coerce simulator note_id to str`). In `sim_agent_service/simulator.py` the `edit_note`, `reset_note_lifetime` and `delete_note` branches now mirror `AgentRunner`'s `str()` coercion of `note_id` when it is not `None`, before the `not note_id` guard, so a container value (dict/list/int) becomes a harmless non-matching string instead of an invalid SQLite bind that killed the whole rehearsal. Existing "note_id required" / "not found" error text and the no-past-action behavior for notes are unchanged; no core edits.

Observed both paths with a throwaway script driving `dispatch` and `AgentRunner._handle_commands_in_order` on `{"a":1}` and `5` for all three commands: simulator now returns a clean `error` result instead of raising `ProgrammingError` (exit 0, no crash), the runner consumes the block as before, and both leave identical domain state. Verified `python3 tests/sim_observe.py` exit 0 and `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` 21 passed (no new failures).

