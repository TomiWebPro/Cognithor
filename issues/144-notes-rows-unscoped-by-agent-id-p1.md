# [P1] Notes rows and note commands are keyed by bare `note_id` with no `agent_id` scoping (cross-agent read/tamper/delete)

- Status: done
- Area: security
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18-v2)
- App/core paths:
  - `core/notes/notes_handler.py:65-68,91-134` (`get_note`, `update_note`, `delete_note`, `extend_note`, `_increment_count`, `_check_and_delete_expired` — all `WHERE id = ?`)
  - `core/notes/notes_handler.py:35-46` (`_generate_note_id` uses `random.choices`, not `secrets`)
  - `core/notes/notes_handler.py:188-203` (`NoteTabHandler.generate_interface` renders any note by id)
  - `core/agent/runner.py:300-340` (`edit_note` / `reset_note_lifetime` / `delete_note` pass model `note_id` straight through)
  - `sim_agent_service/simulator.py:600-688` (same three commands, both modeled paths)
  - `api_service/routers/notes_router.py:67-124` (`/notes/{note_id}` GET/PUT/DELETE/extend)

## Problem
`agent_notes` stores an `agent_id` column (`core/notes/notes_handler.py:22-23`), but every row-level accessor filters only on the primary key:

```python
# core/notes/notes_handler.py:65
def get_note(self, note_id: str):
    return self._svc.query_one("SELECT * FROM agent_notes WHERE id = ?", (note_id,))
# :106
def delete_note(self, note_id: str) -> None:
    self._svc.execute("DELETE FROM agent_notes WHERE id = ?", (note_id,))
```

`update_note`, `extend_note`, `_increment_count` and `_check_and_delete_expired` use the same bare-id `UPDATE`/`DELETE`. Both dispatch paths take a **model-supplied** `note_id` and call these methods (`core/agent/runner.py:301-332`, `sim_agent_service/simulator.py:605-671`). The `_find_note_tab(agent_id, …)` / tab-close loops in those handlers scope only the *tab* refresh/close, never the note row. `NoteTabHandler.generate_interface` renders any note by id (`notes_handler.py:188-203`), so opening a `__note__` tab with another agent's `note_id` displays that agent's note body. Note ids are 8 chars from `random.choices` (`notes_handler.py:35-40`, not a CSPRNG). The `/notes/{note_id}` API routes (`notes_router.py:67-124`) repeat the same unscoped read/mutate for any authenticated caller.

This is distinct from #107 (spoofed `agent_id` in `execute` params — fixed) and #027 (tab-id ownership): neither adds owner scoping to `agent_notes` row accessors, and no existing issue names the note data layer.

## Why it matters (vision link)
VISION.md: "Safe by default … no secrets in code" and the security audit lens; the harness's whole design is per-agent state isolation ("state is tabs"). A cross-agent read/overwrite/extend/delete breaks both confidentiality and integrity of another agent's memory tier, and the 8-char non-crypto id is not a security boundary.

## Suggested fix
Core change unavoidable (the data layer is frozen `core/`; gate owns it). Thread `agent_id` into every `NotesManager` row accessor and add `AND agent_id = ?` to each `SELECT`/`UPDATE`/`DELETE` (or reject on owner mismatch with a clear error). Update the runner, simulator and notes routes to pass the trusted `agent_id` (never a model-supplied one) and surface `{"success": false, "error": "note not found"}` for a foreign/unknown id. Keep result shapes and note-tab rendering identical. Observe via `python main.py -s`: agent A cannot read, edit or delete agent B's note by id; an owned note still round-trips create→edit→extend→delete.

## Builder notes
Fixed in commit `fix: #144 ...` (core/notes/notes_handler.py,
core/agent/runner.py, sim_agent_service/simulator.py,
core/app/app_manager.py, api_service/routers/notes_router.py).
`NotesManager` row accessors (`get_note`, `update_note`, `delete_note`,
`extend_note`, `_increment_count`, `_check_and_delete_expired`) take an
optional `agent_id` and add `AND agent_id = ?` when given; runner and
simulator note commands pass the trusted acting `agent_id`, so a foreign
id behaves exactly like an unknown id (`{"error": "Note '<id>' not found"}`).
`NoteTabHandler` scopes its render to the tab owner's `agent_id`, and both
`open` dispatch paths stamp the trusted acting `agent_id` into `__note__`
tab params (overwriting spoofed values), closing the render-by-id vector.
Bare `/notes/{note_id}` API routes now require an `agent_id` query param and
scope all accessors to it (foreign id -> 404). `_generate_note_id` uses
`secrets.choice` instead of `random.choices`. Result shapes unchanged.
Observed via simulator `_dispatch` (open/execute/context): agent A edit /
extend / delete of agent B's note all return "not found"; A opening
`__note__` with B's id renders "(this note has been removed)" with no body
leak; B's own edit round-trip and A's own create->edit->delete round-trip
succeed.
