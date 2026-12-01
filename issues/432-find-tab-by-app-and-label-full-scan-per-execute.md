# [P2] `_find_tab_by_app_and_label()` loads every tab's full interface text on every `execute()` just to compare two scalar columns

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `core/app/app_manager.py:1310-1314` — the helper loops `for rec in self.list_open_apps(agent_id)` and only
    reads `rec.app_id` and `rec.tab_label`:
    ```python
    def _find_tab_by_app_and_label(self, agent_id, app_id, tab_label):
        for rec in self.list_open_apps(agent_id):        # full tab store
            if rec.app_id == app_id and rec.tab_label == tab_label:
                return rec
        return None
    ```
  - `core/app/app_manager.py:776-781` — `list_open_apps()` is
    `SELECT * FROM agent_open_apps WHERE agent_id = ? ORDER BY opened_at` and builds a full
    `AgentOpenAppRecord` (including the entire stored `interface_text`) per row.
  - `core/app/app_manager.py:947-955` — the call site, in the shared `_update_tabs` result handler:
    one full scan **per `_update_tabs` entry** on every `execute()`. All 74 apps' handlers reference
    `_update_tabs`, so this is effectively a per-execute cost.
  - Non-duplication: #269 is the per-tab `get_open_app()` **point query** in `refresh_interface()` on the
    context-rebuild path; #291 is the app-facing `ctx.list_open_tabs()` accessor and its fix only drops the
    `interface_text` field from that dict (it does not touch this internal `list_open_apps()` call); #293 is
    `context_audit`'s double scan; #260 covers the reserved-key/authority bug in this same loop, not the
    column selection. None names `_find_tab_by_app_and_label`'s full-store scan.
  - Scaling: open #259 establishes that open-tab count is unbounded; single-tab renders already reach
    6–9 KB (#375 pdf_reader, #400 terminal).

## Problem

Every app that updates one of its own tabs through `_update_tabs` pays a full scan of the agent's entire
open-tab store — materializing each tab's complete stored render and `_row_to_record` object — only to
compare two scalar columns and discard all the rest. In a 40-tab world with 1–10 KB of stored interface
text per tab, that is ~40–400 KB of `interface_text` allocated and thrown away per `_update_tabs` entry,
per execute, on top of the per-tab point query already filed in #269. Because tab count is unbounded
(#259), the waste grows with the agent's accumulated world and is paid on every app execution.

This is pure allocation: no behavior depends on the extra columns. It is also paid again on the
context path — `_increment_note_counts()` (`app_manager.py:1269-1294`) and `sync_notes_tabs()`
(`:1026`) make the same full `list_open_apps()` call each turn — so the same oversized fetch happens
both when an app executes and when the world is rebuilt.

## Why it matters (vision link)

`VISION.md:24-25` — the context is rebuilt every turn and "every wasted token in `generate_interface()`
is paid on EVERY turn. Bloat is the enemy." `VISION.md:27` asks for a "Lean and fast" harness and
`VISION.md:33` names "untruncated listings, duplicate context" and unbounded work as first-class audit
lenses. A full-store fetch whose result is discarded is exactly the duplicate/unbounded work the lens
targets, and it sits on the shared execute path used by every app.

## Suggested fix

Core-local, one session (fix dept owns `core/`), behavior-neutral:

1. Replace the body of `_find_tab_by_app_and_label()` (`app_manager.py:1310-1314`) with a projected,
   owner-scoped lookup that selects only the identity columns it needs, e.g.
   `SELECT id, app_id, tab_label FROM agent_open_apps WHERE agent_id = ? AND app_id = ? ORDER BY opened_at`,
   comparing `tab_label` in Python with the current `tab_label IS NULL` semantics preserved. Optionally add
   `LIMIT 1` if the app-contract guarantees at most one tab per `(app_id, tab_label)`; otherwise keep the
   first-match behavior byte-identical.
2. Do **not** change `list_open_apps()` itself (shared by many callers) or the `_update_tabs` result
   payload — the fix is confined to this helper's query. Leave #269/#291/#293's fixes independent.
3. The same projected-fetch pattern can be applied to `_increment_note_counts()` (`:1269-1294`), which
   needs only `id`, `params` and `app_id` — but do it as a separate change if the note-lifetime/expiry
   behavior cannot be observed byte-identically in one session.
4. Observe, don't assert: open several tabs with large interfaces in `python -m cli_service.server -s`,
   execute an app that calls `_update_tabs`, and read the rebuilt context with
   `python3 tests/sim_observe.py`. Tab updates must still find and refresh the same tab; only the discarded
   column materialization disappears. Read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
