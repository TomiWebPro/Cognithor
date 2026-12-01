# [P1] source_dedup/temporal_audit render seedable cluster and verdict fields up to ~8k chars every turn

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/source_dedup/handler.py:680-684` — `success_lines()` appends `row.get('canonical','')`, `','.join(row.get('member_ids') or [])` and `row.get('reason','')` verbatim; the sibling `Drop:`/`Thin:`/`Next:` lines at `:687-693` *are* capped with `_cap(..., 200/200/360)`
  - `apps/source_dedup/handler.py:698-702` — final `truncate_lines(rendered, max_lines=_INTERFACE_LINES)` has no `max_chars`, so only the *total* is bounded, never a single line's width
  - `apps/temporal_audit/handler.py:553-561` — `As of: {state.get('as_of')}` rendered raw
  - `apps/temporal_audit/handler.py:573-577` — `verdict`, `cue`, `','.join(row.get('source_dates', []))` and `reason` rendered raw; the paired `Next:` handoff at `:580-581` *is* capped at 400 chars
  - `apps/temporal_audit/handler.py:584-588` — final `truncate_lines(..., max_lines=_INTERFACE_LINES)` with no `max_chars`
  - `core/agent/command_input.py:253,269` — `RESERVED_ACTION_KEYS = {agent_id, _tab_label, _app_config}`; neither `dedup_state` nor `audit_state` is reserved or `_`-prefixed, so a model can seed arbitrarily long values via `open_app` params
  - `core/app/app_manager.py:1136,1143-1144` — all tabs re-rendered on every context build; `core/agent/runner.py:139,224` builds context twice per production turn

## Problem

Both renderers append model-supplied fields as single unbounded lines. The outer
line-count/`max_chars=8000` budget does not help: one oversized field consumes
the whole budget and evicts the counts and rows that make the tab useful, with
no per-field truncation marker. In `temporal_audit` a 20k-char `as_of` even
pushes the `Claims:`/`Cued:`/... counters out of the rendered output entirely.
Measured on this checkout by calling the real `generate_*_interface()` functions
with 20,000-char seeded values (read-only, generated output observed, cl100k):

| app / seeded field | empty → seeded chars | longest line | empty → seeded tokens |
|---|---:|---:|---:|
| `source_dedup.clusters[].canonical` / `member_ids` / `reason` (`:681-684`) | 222 → 8,070 | 7,897 | 75 → 1,052 |
| `temporal_audit.as_of` / `rows[].verdict` / `cue` / `source_dates` / `reason` (`:554,:574-576`) | 232 → 8,071 | 7,947 | 87 → 1,038 |

Because state is tabs and not a transcript, a value seeded once is re-paid on
every context build for the tab's life (~1k tokens per app per build, twice per
production turn). `#041` context budgeting can only collapse the section
*after* the render cost has already been paid, so the harness renders text the
model never sees. In both functions a sibling field is explicitly capped, so
the omission is a clear inconsistency a builder can resolve in one session.

This is the next disjoint batch in the established interface-echo family
(`#274` / `#473` / `#500` / `#533` / `#544` / `#551`). Grep of every one of
those batch issues plus `#547` and `#513` shows **neither app is named in any
of them** — they enumerate disjoint app sets. Existing issues that do name
these apps target other mechanisms: `#382` (source_dedup `Next:` handoff JSON
truncated mid-token) and `#407` (temporal_audit `Next:` handoff JSON) concern
fields that are *already* capped; `#121` (done, field-cap helper) and `#488`
(`_row_get` helper) are leverage requests about helper extraction, not render
width; `#121`, `#159`, `#196`, `#261`, `#270`, `#272`, `#287`, `#530`, `#532`,
`#545` cover shared-state/coercion concerns. None describes these raw render lines.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy."
`VISION.md:33` — "verbose interfaces, untruncated listings, duplicate context."
`VISION.md:22-23` requires the human rehearsing the turn to see the same
truthful world as the agent, but a giant single line evicts the identifying
counts and rows. Per-field `truncate_text()` calls stay inside each app's
renderer, honoring extension-only growth (`VISION.md:12-15`) — no frozen-core
or gate-owned `apps/_lib/` edit.

## Suggested fix

App-local only; one builder session can cover both handlers.

1. Before appending, cap each named field with `truncate_text(value,
   max_chars=120-200, marker='...')` (already in `apps/_lib/output.py`),
   keeping the labels intact: `canonical` / `member_ids` / `reason` in
   `source_dedup`, and `as_of` / `verdict` / `cue` / `source_dates` / `reason`
   in `temporal_audit`. Leave the already-capped `Drop:`/`Thin:`/`Next:` lines
   unchanged.
2. Keep the full values in tab params and execute results — bound only what is
   displayed (per `#274`). Do not change result-row caps, `config_schema`,
   `dedup_state`/`audit_state` shapes, or any mode/validation logic.
3. Verify by observation, not assertion (agent.md testing rules): in
   `python -m cli_service.server -s` / `python3 tests/sim_observe.py`, open
   each tab with a 20k-char seeded value and READ the rebuilt context — confirm
   a short preview plus marker, that the counts and rows remain visible, and
   that short values render exactly as before.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

