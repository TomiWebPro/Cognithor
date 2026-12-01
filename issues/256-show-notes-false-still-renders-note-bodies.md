# [P1] `show_notes=False` still feeds every note body to the model via per-note tabs

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/app/app_manager.py:826-836` — `ensure_persistent_tabs` hides only `__notes__`, not `__note__` per-note tabs
  - `core/app/app_manager.py:1119-1121` — `get_agent_context` calls `ensure_persistent_tabs(..., show_notes=...)` then unconditionally `sync_notes_tabs`
  - `core/app/app_manager.py:1019-1038` — `sync_notes_tabs` re-creates one `__note__` tab per note regardless of visibility flags
  - `core/notes/notes_handler.py:250-251` — the `__note__` renderer emits `row["content"]` (the full note body)
  - Contrast: done `issues/096-simulator-input-ignores-note-diary-visibility-p1.md` — fixes only the simulator's flag *propagation* and explicitly makes "no core change"

## Problem

`show_notes=False` is supposed to remove the notes memory tier from an agent's
world. `ensure_persistent_tabs` does delete the `__notes__` command tab:

```python
# core/app/app_manager.py:829-830
if not show_notes:
    hidden.add("__notes__")
```

But `get_agent_context` immediately calls the note-tab synchronizer with no
flag check:

```python
# core/app/app_manager.py:1119-1121
self.ensure_persistent_tabs(agent_id, ..., show_notes, show_diary, show_time)
if notes_manager is not None:
    self.sync_notes_tabs(agent_id, notes_manager)   # ignores show_notes
```

`sync_notes_tabs` (`:1019-1038`) creates one `__note__` tab per stored note, and
`NoteTabHandler.generate_interface` renders `row["content"]` in full. I verified
on a temp-DB probe that a note whose body is `SECRET-BODY-xyz` appears verbatim
in the rebuilt context even with `show_notes=False`. `to_delete` at `:836-841`
only covers `_SYSTEM_PERSISTENT_APPS` (`__notes__`, not `__note__`), so the
per-note tabs survive.

Because both `AgentRunner.run()` and simulator `_dispatch` build context through
this same `get_agent_context`, the flag is silently violated on **both** paths:
the model still receives note content the agent config says to hide, while a
human rehearsing the same agent sees a context that does not match the stated
visibility policy. This is a distinct bug from #096 (which fixed only the
simulator's `_handle_input` flag propagation, simulator-only).

## Why it matters (vision link)

`VISION.md:22-23` — a human must always be able to step into the agent's shoes
and see exactly what it sees; a visibility flag that is honored on one tab but
silently bypassed on another makes that impossible. `VISION.md:24-25` — context
is rebuilt every turn, so hidden note bodies are re-paid on EVERY turn
("Bloat is the enemy"). The flag is the agent's stated memory policy; feeding
the content anyway is both a privacy/correctness break and a repeated token
cost.

## Suggested fix

Core change is unavoidable here — the leak is in the core-owned context builder
(the `__note__` renderer is a built-in system tab, not an installable app), and
the fix must live in `core/app/app_manager.py` so runner and simulator stay
identical (agent.md testing rule #3). One session:

1. In `get_agent_context` (`:1119-1121`), gate `sync_notes_tabs` on
   `show_notes`. When `show_notes=False`, also delete any existing `__note__`
   tabs for the agent before loading the tab set (mirror the `to_delete`
   pattern at `:836-841`), so a flag change mid-session takes effect.
2. Keep the runner and simulator on the shared builder — do not add a
   simulator-only special case (that would recreate the drift #096 removed).
   Leave note recording/expiry (`advance_turn`) untouched; only rendering is
   suppressed.
3. Verify by observation with `python -m cli_service.server -s`: on an agent
   with `show_notes=False` that owns a note containing a sentinel string, drive
   a normal turn and read the rebuilt context — the sentinel must not appear;
   flip the flag to true and confirm the note returns; confirm a default agent
   is byte-for-byte unchanged.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.
