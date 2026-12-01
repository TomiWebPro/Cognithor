# [P1] Unbounded note title renders verbatim in the `__note__` system-tab header on every turn

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `core/notes/notes_handler.py:250` (`title = row["title"] or "untitled"`, raw DB value) and `:268` (`f"[Note: {title}]"` — the **first line** of the section, re-rendered every turn)
  - `core/agent/runner.py:387,396,412` and `sim_agent_service/simulator.py:710,720,750` — `create_note` / `edit_note` accept `title` with no length bound on either path
  - `core/app/app_manager.py:80-90` (`_MAX_TAB_LABEL_CHARS = 120` caps `tab_label`, **not** the stored note title), `:60-70` (`_compact_tab_section` keeps the header line verbatim), `:1084-1090` (`_apply_context_budget` skips `__`-prefixed system tabs)
  - Contrast: done `issues/113` and `issues/199` capped only the note **body** preview (12 lines / 1200 chars); done `issues/242` capped `tab_label`; no open issue names the note title or `[Note:`

## Problem

`NoteTabHandler.generate_interface` caps the note body but interpolates the
title straight into the section header:

```python
# core/notes/notes_handler.py:250,258-268
title = row["title"] or "untitled"                  # no cap
...
preview = preview[:_NOTE_TAB_MAX_CHARS]             # body is bounded (issue #199)
lines = [
    f"[Note: {title}]",                             # header is NOT bounded
    "  Status: Open", ...
]
```

Measured on current `main` by driving one simulator dispatch with
`{"command":"create_note","title":"T"*100000,"content":"short"}`:

```
tab_label_len            120     # issue #242 cap works on tab_label ...
note_interface_chars     100345  # ... but the DB-title header is 100,008 chars
assembled_context_chars  101466  # context_char_budget = 32000 → 3.2x over
```

The 100k-character title is paid on **every subsequent turn** and written into
the saved context. The existing defenses do not help: `#041`'s global budget
exempts `__`-prefixed system tabs (`app_manager.py:1090`), and even if the tab
were eligible, `_compact_tab_section` preserves the header line verbatim
(`:60-70`). The `tab_label` cap in `#242` is applied to the open command's
label, not to the title embedded by `NoteTabHandler`. `edit_note` can inflate
the same field later (`runner.py:412`, `simulator.py:750`), and the API's
notes router accepts title verbatim too.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so **every wasted token in
`generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33
names "untruncated listings" and "verbose interfaces" as first-class waste.
The note tier is deliberately body-capped (#199) and labels are deliberately
capped (#242); leaving this one model-controlled field uncapped defeats both
hardening passes and lets a single note dominate every future prompt, crowding
out the live tab world the human must observe (agent.md testing rules #1–#3).

## Suggested fix

A core edit is unavoidable: `NoteTabHandler` and the note command branches are
built-in tiers/harness, not apps, and `apps/_lib/` is gate-owned.

1. Cap `title` at both input choke points (runner `create_note`/`edit_note` at
   `core/agent/runner.py:387,412` and simulator `:710,750`) to the same
   `_MAX_TAB_LABEL_CHARS` (120) with an explicit truncation marker, so both
   paths store the same bounded value.
2. Defense in depth in `core/notes/notes_handler.py:250`: truncate `title` to
   120 chars before building `f"[Note: {title}]"`, so titles already stored
   via the API or older sessions cannot bypass the input caps.
3. Keep the body preview caps (#199) and tab-label cap (#242) unchanged.
4. Verify by observation in `python -m cli_service.server -s`: `create_note`
   with a 10,000-char title, then `edit_note`/rebuild — the `[Note: ...]`
   header in both the emitted and saved context must be ≤ 120 chars plus a
   truncation marker, and the body preview must remain bounded.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

