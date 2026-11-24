# [P2] `(persistent tab)` tag re-emitted for every persistent section on every rebuilt context

- Status: open
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/app/app_manager.py:1115-1124` (`_format_section`), specifically `:1122-1123`
  - `core/app/app_manager.py:786` (`_SYSTEM_PERSISTENT_APPS` — 6 system tabs)
  - `core/app/app_manager.py:1128-1131` (called once per assembled tab)
  - `core/app/app_manager.py:1145-1167` (called again inside the CW fixed-point render)

## Problem

Every tab section in `get_agent_context()` is passed through `_format_section`,
which unconditionally appends a literal tag for persistent tabs:

```python
# core/app/app_manager.py:1115-1124
def _format_section(rec, index):
    text = rec.interface_text
    ...
    if rec.is_persistent:
        text += "\n  (persistent tab)"   # <- 19 chars, pure overhead
    return text
```

There are six persistent system tabs (`:786`:
`__list_apps__`, `__past_actions__`, `__context_window__`, `__notes__`,
`__diary__`, `__time__`), plus any persistent app tabs. That is ~114 characters
(~29 tokens) of pure per-turn overhead. The tag conveys no actionable
affordance: `close_tab` already rejects persistent tabs with
`"Cannot close a persistent tab"` (`:703`), so no command is enabled by it.
`_format_section` also runs inside the `__context_window__` fixed-point render
(`:1160`), so on turns that require multiple CW passes the same tag is emitted
more than once.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy"; `VISION.md:33` names "verbose interfaces /
static help text" as a waste audit target. This tag is assembly-level static
text, emitted every turn for the six largest always-open tabs, and it survives
every existing guardrail: `#041`'s `_apply_context_budget` explicitly skips
system/persistent tabs (`:1060-1063`), so no compaction can remove it.

## Why not a duplicate

#043, #140, #149 and #150 compact the static help blocks *inside individual
handlers* (`time_handler`, `notes_handler`, `past_actions.py`); #050 targets
hand-rolled *app* interfaces; #199 concerns unbounded note/past-action content.
None names `_format_section` or the `"(persistent tab)"` string — this tag is
added by the context assembler, outside all of those handlers.

## Suggested fix

Core-local, one-line change (this is the context assembler, not an app; no
frozen `api_service/`/`endpoint/` edits):

1. Remove the `if rec.is_persistent: text += "\n  (persistent tab)"` block at
   `core/app/app_manager.py:1122-1123`. Persistence is already implied by the
   tab's presence in every turn and by the tool contract; if a human needs the
   distinction, put it in the one-time `__list_apps__` header instead of in
   every per-turn section.
2. Leave tab numbering, blank-line separators, the CW section and the
   `_apply_context_budget` behavior unchanged.
3. Observe via `python -m cli_service.server -s` that the rebuilt context still
   lists all six persistent tabs with correct `[tab N]` indices and that the
   saved/returned context no longer contains the tag. Run
   `tests/test_core_command_set_parity.py` and `tests/sim_observe.py`.

## Builder notes

