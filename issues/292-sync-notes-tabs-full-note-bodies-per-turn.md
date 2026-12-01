# [P2] sync_notes_tabs() reads every note's full body 2–3× per turn just to compare IDs and titles

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/notes/notes_handler.py:88-92` — `list_notes()` is `SELECT * FROM agent_notes ...` (includes the unbounded `content` column)
  - `core/app/app_manager.py:1019-1038` — `sync_notes_tabs()` uses only `note["id"]` (`:1021`, `:1036`) and `note["title"]` (`:1035`); body never read
  - `core/app/app_manager.py:1062` — `advance_turn()` calls `sync_notes_tabs()` (reached from `core/agent/runner.py:122`)
  - `core/app/app_manager.py:1120-1121` — `get_agent_context()` calls it again (reached from `runner.py:123`; a mutated turn adds a third via `runner.py:206-212`)
  - `sim_agent_service/simulator.py:434` and `_ctx()` at `:408-419` — same repeat on the rehearsal path
  - Contrast: done #026 removed a redundant *second sync call*, not the column selection; open #199 caps note-body *rendering*; done #113 caps the note tab text. None changes which columns this sync reads.

## Problem

`sync_notes_tabs()` only needs each note's identity and title to decide whether
a `__note__` tab must be opened or closed:

```python
# core/app/app_manager.py:1019-1038
notes = notes_manager.list_notes(agent_id)          # SELECT * — full bodies
note_ids = {n["id"] for n in notes}
...
for note in notes:
    if note["id"] not in tab_by_note:
        self.open_app(
            agent_id, "__note__",
            tab_label=note["title"] or "untitled",
            params={"note_id": note["id"], "agent_id": agent_id},
            is_persistent=False,
        )
```

But `list_notes()` selects `*` from `agent_notes`, so every note's full
`content` is fetched from SQLite and materialized even though it is never
referenced. The call is not rare: `advance_turn()` and `get_agent_context()`
each invoke it once per turn, and a turn whose commands mutate state triggers a
third call from the post-command rebuild. With N notes of size S, that is
2–3 × (N·S) characters transferred and discarded per turn. Note bodies are
unbounded at storage (only their *render* is capped by open #199), so one
100 KB note costs ~200–300 KB of DB transfer per turn purely to compare IDs.
The global context budget cannot help because this data never reaches the
context — it is thrown away before rendering.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." This is avoidable I/O on the same rebuild path,
compounded 2–3× per turn and invisible to the context budget. `VISION.md:27`
("Lean and fast") and `VISION.md:33` (waste lens) apply directly.

## Suggested fix

Core-local, one session (fix dept):

1. Add `NotesManager.list_note_meta(agent_id)` selecting only
   `id, title` (plus `created_at` only if the sync needs ordering) from
   `agent_notes WHERE agent_id = ?`, reusing the same owner scoping as
   `list_notes()` (`notes_handler.py:88-92`).
2. Switch `sync_notes_tabs()` (`app_manager.py:1020`) to `list_note_meta()`.
   Leave memory-tier note search (`get_memory_tiers("notes")`) on `list_notes()`
   — it genuinely needs content.
3. Observe, don't assert: in `python -m cli_service.server -s`, create a note,
   advance several idle turns, then edit/expire one and READ the rebuilt
   context. Note tabs must still open, label correctly and expire identically;
   only the fetched columns change. Run `tests/sim_observe.py` and read the
   full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
