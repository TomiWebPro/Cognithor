# [P0] Simulator `edit_note` with no `content` erases the note body; runner no-ops

- Status: open
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `sim_agent_service/simulator.py:599-611` (`content` defaults to `""`)
  - `core/agent/runner.py:271-277` (`content is None` guard)
  - `core/notes/notes_handler.py:91-104` (`update_note` always writes content)

## Problem

The two paths disagree on the meaning of a missing `content` on `edit_note`:

```python
# core/agent/runner.py:272-277
content = cmd_obj.get("content")
if note_id is not None and content is not None:
    self.notes_manager.update_note(note_id, content=str(content), title=title)

# sim_agent_service/simulator.py:599-611
content = item.get("content", "")   # defaults to empty string
...
notes_manager.update_note(note_id, content=content, title=title)
```

For `{"command":"edit_note","note_id":"n1","title":"new title"}` (any edit
with no `content`):
- Runner: `content is None` → no update at all; even the title change is dropped.
- Simulator: `content = ""` → **erases the note body** and applies the title
  change, reporting success and recording a past action.

This is destructive state drift in memory. #118 covers `str()` coercion of
non-string values and the `write_diary` no-content case; #029 covered only
adding `title` support. Neither addresses the `None`-vs-`""` default or a
title-only edit.

## Why it matters (vision link)

agent.md:39-43 and VISION.md:32 — the same command produces different,
destructive memory state depending on path.

## Suggested fix

Make the simulator honor `content is None` as "no edit" (guard the whole
branch, including the title update). Preferably add a shared
`normalize_edit_note(item) -> (note_id, content, title, should_edit)` helper in
`core/agent/command_input.py` used by both paths. Observe a title-only edit in
`python main.py -s` confirming the body is preserved and behavior matches the
runner.

## Builder notes
(leave empty; builder fills in what it did + commit)
