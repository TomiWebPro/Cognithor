# [P2] `__note__` tabs re-render static prose + three command templates (`note_id` repeated 4×) every turn

- Status: done
- Area: waste
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18-v2)
- App/core paths:
  - `core/notes/notes_handler.py:198-212` (`NoteTabHandler.generate_interface`), specifically `:205-211`

## Problem
Each open note tab re-emits a fixed prose block and three full JSON command templates, repeating `note_id` four times per tab:

```python
# core/notes/notes_handler.py:201,205-211
f"  ID: {note_id}",
...
f"  \u23f3 Auto deletes in {remaining} interactions, use command to extend it if you still need this note in memory.",
"  Closing this tab deletes the note.",
"",
"  Commands:",
f'    {{"command": "edit_note", "note_id": "{note_id}", "content": "..."}}',
f'    {{"command": "reset_note_lifetime", "note_id": "{note_id}", "max_interactions": <number>}}',
f'    {{"command": "delete_note", "note_id": "{note_id}"}}',
```

~410 chars ≈ 105 tokens per note tab per turn, scaling with the number of open notes; ~32 of those chars are the redundant 4× `note_id`. Note tabs are auto-created (`sync_notes_tabs`) and stay open across turns, so the cost recurs.

Not already filed: #113 covers only the untruncated note *body* (`f"  {content}"` at `:203`); #140 covers the `__notes__` `NotesCommandHandler` (`:149-169`), not the per-note `NoteTabHandler` (`:175-214`). None targets lines 205-211.

## Why it matters (vision link)
VISION.md: "every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy" and waste lens "verbose interfaces, duplicate context" — the `note_id` and prose are duplicated both within the tab and against `__notes__`.

## Suggested fix
Compact lines 205-211 to a short status line (remaining lifetime + "closing deletes") and a single set of minimal command hints, dropping the repeated `note_id` where the tab's own `ID:` line already supplies it. Keep every command form exactly parseable by runner/simulator and keep the dynamic title/body/remaining state prominent (coordinate with #113's truncation). Observe via `python main.py -s`: a note tab still shows its id/body/lifetime and `edit_note`/`reset_note_lifetime`/`delete_note` remain drivable with fewer repeated tokens.

## Builder notes

Fixed on `build/test` (core-only P2 polish; no dept-owned app dirs, no
`apps/_lib/`, README/BATCH-QUEUE/queue edits). In `core/notes/notes_handler.py`
`NoteTabHandler.generate_interface` the ~410-char static block was replaced by
one live line (`  ⏳ N interactions left; closing deletes`) and one compact
`  Commands:` line. The three JSON command forms are unchanged except that the
literal `note_id` (repeated 4× per tab) is now a `<ID above>` placeholder — the
tab's own `ID:` line supplies the value, matching the placeholder convention in
the other compacted system tabs (#043).

Observed a real note tab on a temp service stack: title, `ID:`, bounded body
preview (#113), remaining lifetime, delete warning and all three command hints
are visible and drivable; no duplicated `note_id` remains in the render.

Verified: `python3 tests/sim_observe.py` exits 0 (includes the simulator's
`edit_note` path); `python3 -m pytest tests/test_apps_file_search.py -q` → 3
passed, no new failures. `tests/test_core_parity.py` + `test_core_command_set_parity.py`
→ 25 passed / 7 xfailed / 1 xpassed; the 3 `missing`-note-id failures are
pre-existing on HEAD without this patch (confirmed by stashing the change).

Commit: `fix: 150-note-tab-static-help-per-turn-p2`
