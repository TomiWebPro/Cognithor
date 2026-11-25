# [P1] Note and past-actions tabs render unbounded content on every turn (context-bloat fixes reverted on main)

- Status: done
- Area: waste
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/notes/notes_handler.py:243` (`content = row["content"] or "(empty)"`), `:253` (emits the full body verbatim), `:251` and `:259-261` (same `note_id` printed four times per tab)
  - `core/past_action/past_actions.py:176-182` (static ~230-char explanation re-emitted every turn), `:184-204` (one line per action, no `(xN)` collapse)
  - `core/past_action/handler.py:33-34` (the fallback renderer duplicates the same verbose paragraph)
  - `core/app/app_manager.py:1037-1078`, specifically `:1062` (`if rec.is_persistent or self._is_system_app(rec.app_id): continue`) — the #041 budget skips exactly these tabs
  - Revert provenance: commit `4da103a` ("unblock gate - revert core edits") removed 47 lines from `notes_handler.py` and 42 from `past_actions.py`; `69b275a` re-applied only #140. #113/#150 (note cap/help) and #093/#149 (past-action collapse/help) are marked done but are broken on `main`.

## Problem

Two system tabs that are rebuilt on *every* turn currently render uncapped
content, and the global char budget cannot help because it exempts persistent
and `__`-prefixed system tabs.

`__note__` tabs: the note body is emitted in full with no length cap, so a
10 KB note is re-paid on every turn until it expires. The same `note_id` is
also rendered four times (header, command hints ×3).

```python
# core/notes/notes_handler.py:243,251,253,259-261
content = row["content"] or "(empty)"
...
f"  ID: {note_id}",
...
f"  {content}",                       # no truncation
f'    {{"command": "edit_note", "note_id": "{note_id}", ...}}',
f'    {{"command": "reset_note_lifetime", "note_id": "{note_id}", ...}}',
f'    {{"command": "delete_note", "note_id": "{note_id}"}}',
```

`__past_actions__` tabs: a two-sentence static paragraph is repeated every
turn, and each of the (default 15) actions becomes its own near-identical line
with no repeated-action grouping:

```python
# core/past_action/past_actions.py:179-180,204
lines.append("  Your past actions will be truncated after ...")
lines.append("  You will no longer be able to see or know that action.")
...
lines.append(f"  {ts}{role_label}: {display}")   # no (xN) collapse
```

Verified on current `main`: no `NOTE_TAB_MAX_*` constants or
`past_actions_help_lines()`/`COLLAPSE_REPEATED_ACTIONS` exist; `git show 4da103a`
confirms the removals; both tabs are persistent/system so
`app_manager.py:1062` excludes them from `_apply_context_budget`. #113/#150
and #093/#149 are done, not open, so no open issue covers the current state.

## Why it matters (vision link)

VISION.md:24-25: "context is rebuilt every turn, so **every wasted token in
`generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:3-4
says the agent's whole world is the tabs rebuilt from `generate_interface()`.
Notes and past actions are two of the three built-in memory tiers (agent.md:24),
so their unbounded rendering is paid continuously for the life of the agent,
and the one global mitigation (#041) structurally skips them.

## Suggested fix

Core-unavoidable: both renderers live in frozen `core/`, so state the
VISION.md:13 / COORDINATION.md rule 2 exception and let gate land the change.

1. Re-apply the #113/#150 note-tab caps: truncate the body to a fixed
   char/line budget with a visible `(truncated)` marker, and render `note_id`
   once instead of four times.
2. Re-apply the #093/#149 past-action compaction: collapse consecutive
   identical actions to one line with an `(xN)` count, and replace the static
   paragraph with a short `Window: last N actions` line; fix the duplicate in
   `core/past_action/handler.py:33-34` too.
3. Observe (don't assert) via `python -m cli_service.server -s`: open a tab
   with a long note and drive 15 identical actions, then read the rebuilt
   context with your own eyes — the per-turn text must stay bounded and the
   `(xN)`/truncation markers must be visible. Confirm a short note and a short
   action history render exactly as before.

## Builder notes
Re-applied the reverted #113/#150 and #093/#149 presentation caps to the
frozen-core renderers (VISION.md:13 / COORDINATION.md rule 2 exception):

- `core/notes/notes_handler.py`: restored `_NOTE_TAB_MAX_LINES = 12` /
  `_NOTE_TAB_MAX_CHARS = 1200`, a `(note truncated: N lines, M chars total;
  full content via list_notes)` marker, and the compact lifetime + one-line
  command block so `note_id` renders once instead of four times. Full body
  remains in storage and list_notes/agent_notes.
- `core/past_action/past_actions.py`: restored `past_actions_help_lines()`
  (`Window: last N actions`) shared by both renderers and the presentation-only
  `COLLAPSE_REPEATED_ACTIONS` grouping (`(xN)` count on runs of identical lines;
  storage/max_count/chronological order untouched).
- `core/past_action/handler.py`: uses the shared compact help lines in the
  no-actions branch, removing the duplicated ~230-char paragraph.

Observed: a 4,275-char/42-line note renders a bounded 1,618-char tab with
`note_id` appearing once; six identical past actions render as one
`HARNESS [git] ... (x6)` line (98-char tab). Short notes/histories keep their
original form. `python3 tests/sim_observe.py` exit 0 (READ full output, no
tracebacks); `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed,
no new failures vs baseline. Committed as `fix: note-and-past-actions-tabs-unbounded-per-turn-bloat`.
