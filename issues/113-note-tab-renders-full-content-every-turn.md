# [P1] `__note__` tabs render full note content every turn (no truncation)

- Status: open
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

