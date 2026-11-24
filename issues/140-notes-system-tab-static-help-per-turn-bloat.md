# [P2] `__notes__` system tab emits a long static help paragraph every turn (per-turn context bloat)

- Status: done
- Area: waste
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `core/notes/notes_handler.py:149-169` (`NotesCommandHandler.generate_interface`; static text at `:160` and `:162-167`)
  - `core/app/app_manager.py:479` (`__notes__` is a persistent system app), `:718-720` (default `show_notes=True`)

## Problem
The `__notes__` persistent tab, on by default for every agent, re-renders a completely static ~800-character help block on every context rebuild:

```python
# core/notes/notes_handler.py:160-168
"  Use notes to keep important context and plan your upcoming actions. Notes automatically run down from 10 interactions ...",
"",
"  Manage your notes with these commands:",
"",
'    {"command": "create_note", ...}',
'    {"command": "edit_note", ...}',
'    {"command": "reset_note_lifetime", ...}',
'    {"command": "delete_note", ...}',
```

`get_agent_context()` rebuilds every tab's interface each turn, so this immutable help text is re-paid on every turn for every agent. This is the same defect already filed for the Time and Diary tabs in #043, but #043's concrete paths/problem name only `time_handler.py` and `diary_handler.py` and its fix item #3 only *optionally* mentions auditing notes — no issue actually files the notes block. #113 covers individual `__note__` body content, not this command/help tab. This issue is scoped specifically to `NotesCommandHandler.generate_interface`.

## Why it matters (vision link)
VISION.md:24-25: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." A fixed ~200-token block on a default-on tab is pure per-turn tax that crowds out dynamic state, hurting small/local models.

## Suggested fix
Compact the static help in `NotesCommandHandler.generate_interface` to minimal single-line command hints while keeping dynamic note state prominent, preserving the exact command forms the simulator/runner parse (do not change the protocol). Keep the tab human-operable via `python main.py -s`. Observe before/after that notes remain usable and contribute fewer repeated tokens each turn. Coordinate with #043 so the same compact style is applied consistently across Time/Diary/Notes.

## Builder notes
Compacted the static help in `NotesCommandHandler.generate_interface` (`core/notes/notes_handler.py`). The default-on `__notes__` persistent tab previously re-rendered a ~800-char prose paragraph plus four full command templates on every context rebuild. Replaced with a single compact `Commands:` line using the same style as the #150 `NoteTabHandler` fix. The four JSON command strings are kept byte-identical to the originals, so the shared simulator/runner brace parser sees the exact same protocol (no command form changed). `#043` Time/Diary tabs already use the compact style; this brings Notes in line. No shared helper was needed (single-handler text compaction), so no `proposals/_lib-requests.md` entry. Verified via `python3 tests/sim_observe.py` (exit 0) and `python3 -m pytest tests/test_apps_file_search.py -q` (3 passed). Commit: `fix: 140-notes-system-tab-static-help-per-turn-bloat` on `build/test`.
