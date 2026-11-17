# [P2] `reset_note_lifetime` defaults `max_interactions` to 10 in simulator but requires it in runner

- Status: open
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `core/agent/runner.py:260-275` — `max_int = cmd_obj.get("max_interactions")` (no default; if `None` the command is never consumed, `:263,268`)
  - `sim_agent_service/simulator.py:616-640` — `max_int = item.get("max_interactions", 10)` at `:622`, then `extend_note(...)`
  - `core/notes/notes_handler.py:109-114` — `extend_note` requires an int

## Problem

For `{"command":"reset_note_lifetime","note_id":"n1"}` with no `max_interactions`:

- Simulator resets the note lifetime to the default `10` and records `SUCCESS: Note lifetime reset` (`simulator.py:622,632-639`).
- Runner reads `None`, fails both guards at `runner.py:263` and `:268`, leaves `consumed = False`, so the JSON block stays in the agent's response text and **no reset happens at all**.

This is a different command and parameter than #029 (which covers `create_note.max_interactions` and `edit_note.title`). `create_note` has no behavioral default drift because `NotesManager.create_note` itself defaults to 10 (`notes_handler.py:53`); `reset_note_lifetime` has no such shared default.

## Why it matters (vision link)

`agent.md:39-43` simulator-is-contract; VISION.md:32. A valid simulator command is silently ignored in production, so a human rehearsing note-lifetime resets cannot trust the observation.

## Suggested fix

Make the default symmetric — either change `runner.py:262` to `cmd_obj.get("max_interactions", 10)`, or (better) define one `DEFAULT_MAX_INTERACTIONS` in a shared helper and reference it from `notes_handler.py`, `runner.py:262` and `simulator.py:622` so the default cannot re-diverge. Confirm identical resulting `max_interactions` on both paths in `tests/sim_observe.py`.

## Builder notes

