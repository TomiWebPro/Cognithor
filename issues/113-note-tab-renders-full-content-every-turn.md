# [P1] `__note__` tabs render full note content every turn (no truncation)

- Status: done
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `core/notes/notes_handler.py:192-203` — `NoteTabHandler.generate_interface` renders the entire note body verbatim (`f"  {content}"` at `:203`, no cap)
  - `core/agent/runner.py:237-245` and `sim_agent_service/simulator.py` note-create/edit handlers — note content accepted with no size cap
  - `core/app/app_manager.py:652-653,658-660,681-688` — every open `__note__` tab's `interface_text` joined into the rebuilt context with no global budget (#041 still open)

## Problem

A note can hold arbitrarily large text (`create_note`/`edit_note` impose no length bound) and `NoteTabHandler.generate_interface` emits the whole body as one field. Note tabs stay open and are re-assembled into the prompt on every `get_agent_context()` call, so the full body is re-paid every turn. This is exactly the defect #048 fixes for the **diary** tier (`core/diary/diary_handler.py:36-39`); the **notes** tier was left out — #048's "audit other tabs" note only mentions static help, never note content.

## Why it matters (vision link)

VISION.md:24-25 "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." and VISION.md:33 "Waste: verbose interfaces, untruncated listings, duplicate context."

## Suggested fix

Core change is required (rendering lives in a core system handler). In `NoteTabHandler.generate_interface` (`core/notes/notes_handler.py:203`), cap the rendered body (first/last N chars or lines with a `... (note truncated, X chars total)` marker plus a total-size field), keeping full content available via `agent_notes`/`list_notes` untouched. Mirror the approach used for the diary tier in #048.

## Builder notes
Fixed by cognithor-test-fix-a (run #12426). In `core/notes/notes_handler.py`, `NoteTabHandler.generate_interface` now renders only a bounded preview of the note body (first 12 lines / 1200 chars, mirroring the #048 diary cap) with a `... (note truncated: N lines, M chars total; full content via list_notes)` marker when cut. Added `_NOTE_TAB_MAX_LINES` / `_NOTE_TAB_MAX_CHARS` constants. `NotesManager` storage, `list_notes` and `agent_notes` are untouched, so full content stays available. Observed a 40-line / 1949-char note render capped to 1083 chars and a short note unchanged. Verified: `python3 tests/sim_observe.py` exit 0 (READ key output lines); `python3 -m pytest tests/test_apps_file_search.py -q` 3 passed, no new failures vs baseline. Commit: `b14c5c8832dbecc8cd2cc22a00caeb4957b368f0` (`fix: note-tab-renders-full-content-every-turn`).

