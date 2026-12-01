# [P1] Unbounded per-note `__note__` tabs + immortal notes bypass the only context budget

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `core/app/app_manager.py:1019-1038` — `sync_notes_tabs()` opens one `__note__` tab per stored note with no count cap; called on **every** rebuild at `:1119-1122`.
  - `core/app/app_manager.py:1088-1091` — `_apply_context_budget()` skips every `rec.is_persistent or self._is_system_app(rec.app_id)`; `:618-619` (`_is_system_app` = `app_id.startswith("__")`) makes **all** `__note__` tabs exempt.
  - `core/notes/notes_handler.py:267-291` — each note tab still emits a header + status + ID + lifetime line + a ~350-char 3-command hint line (≈390 chars) even after #199 capped the *body*.
  - `core/agent/runner.py:389-397,432-442` and `sim_agent_service/simulator.py:715-720,786-808` — `create_note`/`reset_note_lifetime` int-coerce `max_interactions` but never clamp it; `api_service/routers/notes_router.py:62-63,136-137` accepts it verbatim too.
  - Contrast: done #199 caps the note **body**, open #251 caps the note **title**, open #256 is the `show_notes` visibility flag — none cap the **number** of note tabs or the lifetime ceiling.

## Problem

The global context budget (#041, 32,000 chars) is the harness's only structural
guardrail against per-turn bloat, but notes are the one tab class it structurally
cannot bound: `sync_notes_tabs` creates a `__note__` tab for every note, and
`_apply_context_budget` exempts all `__`-prefixed system tabs, so every note tab
is rendered in full on every rebuild no matter how many there are. Worse, notes
are agent-created and `max_interactions` has no upper clamp, so the agent can
make them immortal and grow the count without limit.

Observed on current `main` (temp DBs, `make_services` + 120 `create_note` calls
with `max_interactions=10**9`, then one `get_agent_context` rebuild):

```
NOTES=120 max_int=1e9  note_tabs=120  context_chars=47451  note_headers=120  budget=32000
```

47,451 chars — **1.5× the budget** — from 120 short ("body") notes, with all 120
`[Note: ...]` headers and command hints intact and **zero** compaction markers.
Every one of those chars is re-paid on every subsequent turn and copied into the
saved context. The per-note body cap (#199) and the per-title cap (#251) do not
help: the bloat here is the number of tabs × their fixed per-tab scaffolding,
and none of those tabs is eligible for compaction.

## Why it matters (vision link)

VISION.md:24-25: "context is rebuilt every turn, so **every wasted token in
`generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33
names "untruncated listings" and "duplicate context" as first-class waste. Notes
are one of the three built-in memory tiers (agent.md:24); because they are
agent-writable and can be made immortal, this is an unbounded, model-controlled
prompt inflation that crowds out the live tab world the human must observe
(agent.md Testing rules #1–#3, VISION.md:22-23).

## Suggested fix

A core edit is unavoidable: `sync_notes_tabs`, `_apply_context_budget` and the
note command branches are built-in harness/tier code, not apps, and `apps/_lib/`
is gate-owned (VISION.md:13 / COORDINATION.md rule 2 exception).

1. Clamp `max_interactions` at the shared input choke points (runner
   `core/agent/runner.py:391,432`; simulator `:715,786`; notes router `:62,136`)
   to a sane ceiling with an explicit fallback, so both dispatch paths store the
   same bounded value (keep #137 coercion semantics).
2. Cap the number of `__note__` tabs rendered per rebuild (or notes held per
   agent) and emit a single `(+N more — execute list_notes)` marker, instead of
   one unbounded-per-note tab. An aggregate `__notes__` view is an acceptable
   alternative if it stays human-observable.
3. Make the remaining note tabs count toward (or be eligible for) the #041
   budget so they can no longer defeat it; keep the #199 body and #251 title
   caps unchanged.
4. Verify by observation in `python -m cli_service.server -s`: create ~120 notes
   with a huge `max_interactions`, rebuild, and read the context — it must stay
   near the budget with a visible truncation marker, while a short-note session
   renders exactly as before.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.
