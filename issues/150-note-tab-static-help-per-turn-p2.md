# [P2] `__note__` tabs re-render static prose + three command templates (`note_id` repeated 4×) every turn

- Status: open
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
(leave empty; builder fills in what it did + commit)
