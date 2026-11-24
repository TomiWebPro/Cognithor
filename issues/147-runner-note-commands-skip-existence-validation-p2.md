# [P2] Runner note commands silently no-op on unknown/empty `note_id`; simulator emits explicit errors

- Status: done
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18-v2)
- App/core paths:
  - `core/agent/runner.py:300-311` (`edit_note`), `:312-327` (`reset_note_lifetime`), `:328-340` (`delete_note`)
  - `sim_agent_service/simulator.py:600-630`, `:631-655`, `:656-688` (same commands with explicit validation)
  - `core/notes/notes_handler.py:65-68,91-114` (`get_note`, `update_note`, `delete_note` — unknown ids are SQL no-ops)

## Problem
Production guards only on presence, not validity or existence:

```python
# core/agent/runner.py:300-306
elif command == "edit_note" and self.notes_manager is not None:
    note_id = cmd_obj.get("note_id")
    content = cmd_obj.get("content")
    if note_id is not None and content is not None:
        note_id = str(note_id)
        self.notes_manager.update_note(note_id, content=str(content), title=title)
        ...
        consumed = True
```

An empty-string or unknown `note_id` passes the `is not None` guard; `update_note`/`extend_note`/`delete_note` are `UPDATE/DELETE … WHERE id = ?` no-ops (`notes_handler.py:91-114`). The runner sets `consumed=True` (stripping the JSON block from the response the model/human sees), logs "wrote to note"/"extended"/"deleted", and emits **no error result**. The simulator validates the same commands: empty id → `{"error":"note_id required for …"}` (`simulator.py:613-615,638-640,662-664`); unknown id → `{"error":"Note '…' not found"}` via `get_note` (`:617-621,642-646,666-669`), records an assistant past action and refreshes context.

Concrete trigger: `{"command":"edit_note","note_id":"nonexistent","content":"hi"}` (and `note_id:""` variants of `reset_note_lifetime`/`delete_note`). In rehearsal the human immediately sees the error and can correct the id; in production the agent believes the edit succeeded and the command silently vanishes.

Distinct from #029 (optional params), #118 (str coercion), #112 (default), #137 (coercion), #138 (tab-close scope) and #052 (past-action recording) — none address existence/empty-id validation.

## Why it matters (vision link)
agent.md rule 3: "the simulator is the contract" — `_dispatch` and `AgentRunner` must accept the same commands and expose the same observable outcomes. VISION.md:22-23 requires a human to step into the agent's shoes via the simulator; a command that errors in rehearsal but silently succeeds in production breaks that parity and hides state errors from the observer.

## Suggested fix
In the runner's three note-command branches, reject an empty-string `note_id` and call `notes_manager.get_note(note_id)` before mutating; on missing note emit an observable structured error through `_record_command_outcome` (e.g. `{"error":"Note '…' not found"}`) and leave the block unconsumed, matching simulator payloads. Keep success paths and result shapes unchanged. Observe via `python main.py -s` and a direct runner-path drive: `edit_note`/`reset_note_lifetime`/`delete_note` with an unknown id show the same error in both stacks, while a real note still round-trips.

## Builder notes
- Reworked the runner's `edit_note` / `reset_note_lifetime` / `delete_note`
  branches in `core/agent/runner.py`: an absent/empty `note_id` now records
  `{"error": "note_id required for <command>"}`, and an unknown/foreign id
  (owner-scoped `get_note`) records `{"error": "Note '<id>' not found"}` via
  `_record_command_outcome`. Error cases leave the JSON block unconsumed (no
  false "wrote/extended/deleted" log); success paths and result shapes are
  unchanged. Missing-`content` and non-int-cap no-ops keep their old behavior.
- Observed both stacks with a direct runner/simulator drive (temp DBs): all
  three commands now emit the same error payload on both paths for ids
  `"nonexistent"` and `""`, while a real note still edits / extends / deletes
  correctly. `python3 tests/sim_observe.py` exits 0; `pytest tests/test_apps_file_search.py -q`
  reports 3 passed (no new failures).
- Commit: `fix: 147-runner-note-commands-skip-existence-validation-p2`.
