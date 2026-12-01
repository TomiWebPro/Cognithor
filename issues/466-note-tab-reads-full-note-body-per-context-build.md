# [P2] `__note__` tabs re-read each note's full unbounded body from SQLite on every context build to render a 1.2 KB head

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `core/notes/notes_handler.py:231-265` — `NoteTabHandler.generate_interface`: `:246` calls `get_note()`, `:251` loads the whole `content`, `:260-265` keeps only 12 lines / 1200 chars and discards the rest
  - `core/notes/notes_handler.py:78-86` — `NotesManager.get_note()` → `SELECT * FROM agent_notes WHERE id = ?` (returns full `content`; no column projection)
  - `core/notes/notes_handler.py:18-19` — `_NOTE_TAB_MAX_LINES = 12`, `_NOTE_TAB_MAX_CHARS = 1200` (output cap only)
  - `core/notes/notes_handler.py:57-72` — `create_note`/`edit_note` impose no storage size cap
  - `core/app/app_manager.py:964-986` — system tabs (`__note__`) are explicitly excluded from the per-turn render cache (`not self._is_system_app(record.app_id)` at `:970`), so `generate_interface()` re-runs every build; `:1144` calls `refresh_interfaces` for every context build
  - `core/agent/runner.py:78,139,224` — two `get_agent_context()` builds per successful turn (pre-LLM + post-command); `sim_agent_service/simulator.py:157` registers the same `NoteTabHandler`

## Problem

Done #113 / #199 capped the *rendered* note body, but the *input read* is still unbounded: the handler fetches the entire note row, then throws away almost all of it before rendering a bounded preview.

```python
# core/notes/notes_handler.py:245-265
owner = params.get("agent_id")
row = self._notes_manager.get_note(note_id, owner) if owner else self._notes_manager.get_note(note_id)
...
content = row["content"] or "(empty)"          # full body in memory
...
all_lines = content.split("\n")                # full split
total_chars = len(content)
preview = "\n".join(all_lines[:_NOTE_TAB_MAX_LINES])
if len(preview) > _NOTE_TAB_MAX_CHARS:
    preview = preview[:_NOTE_TAB_MAX_CHARS]     # ~1.2 KB kept, rest discarded
```

`__note__` is a system tab, so `refresh_interface()` never serves a cached render (`app_manager.py:969-970`); `get_agent_context()` regenerates it on every build, and the runner builds context twice per turn (`:139`, `:224`). For N open note tabs with body size S, the harness issues **2·N `SELECT *` reads** and transfers/splits ~**2·N·S characters** per turn to show at most ~1.2 KB·N. Ten 50 KB notes ≈ **1 MB of DB row transfer and 20 full `split()` calls per turn**. The global context budget (`_apply_context_budget`) cannot bound it: the oversized body is discarded before assembly, so only the tiny preview is ever measured.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy"; VISION.md:33 names waste in `generate_interface()` as a first-class lens. Here the waste is a DB read/copy rather than rendered tokens, so the existing render cap (#113/#199) does not touch it — the same structural gap #326 filed for the diary tier (`__diary__` re-reads the whole append-only body to render a 1.2 KB tail) and #453 filed for `__past_actions__` (full content read for a 100-char tail).

## Suggested fix

Core-local; unavoidable because the renderer and `NotesManager` live in frozen `core/` (state the VISION.md:13 / COORDINATION.md rule 2 exception; same as #326/#453).

1. Add `NotesManager.get_note_preview(note_id, agent_id, max_lines, max_chars)` that returns only `title`, `max_interactions`, `interaction_count`, a total line/char count computed in SQL, and the bounded head — cut at the Nth newline with `instr`/`substr` and cap at `max_chars` — without loading the full `content` into Python. Leave `get_note()` / `list_notes()` lossless for callers that need the whole body (e.g. `list_notes` command).
2. Switch `NoteTabHandler.generate_interface` (`:246`) to the preview reader. Keep the rendered text byte-identical, including the `(note truncated: …)` marker.
3. Observe, don't assert (`agent.md` rule 1): via `python -m cli_service.server -s` / `tests/sim_observe.py`, open a tab on a very long note and READ the rebuilt context — the preview and marker must be unchanged; a short note must render exactly as before.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
