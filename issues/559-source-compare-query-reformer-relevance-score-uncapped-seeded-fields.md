# [P1] source_compare/query_reformer/relevance_score render model-seeded state fields up to ~8k chars every turn

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/source_compare/handler.py:456-460` — `A: {last.get('label_a')}  B: {last.get('label_b')}` rendered raw
  - `apps/source_compare/handler.py:471-477` — row line renders `row.get('reason','')` verbatim; the sibling `a_snippet`/`b_snippet` at `:474-475` *are* capped with `_clean_str(..., 90)`
  - `apps/source_compare/handler.py:493` — `truncate_lines(rendered, max_lines=_INTERFACE_LINES)` with no `max_chars` (default 8000 in `apps/_lib/output.py:19`)
  - `apps/query_reformer/handler.py:507-513` — rows rendered as `[strategy] query — reason`, all three raw; the sibling `Next:` handoff at `:516` *is* capped with `_cap(handoff, 360)`
  - `apps/query_reformer/handler.py:522` — final `truncate_lines(..., max_lines=_INTERFACE_LINES)` with no `max_chars`
  - `apps/relevance_score/handler.py:314-321` — `_render_rows()` joins `matched_terms` and appends `reason` and `url` raw; sibling `Goal`/`Top`/`Fetch:` fields at `:330-336` *are* capped
  - `apps/relevance_score/handler.py:370` — final `truncate_lines(..., max_lines=_INTERFACE_LINES)` with no `max_chars`
  - `core/agent/command_input.py:253` — `RESERVED_ACTION_KEYS = frozenset({"agent_id", "_tab_label", "_app_config"})`; `last_compare` / `reform_state` / `results_state` are neither reserved nor underscore-prefixed
  - `core/app/app_manager.py:673-674` — `open_app` strips only those reserved keys, so a model can seed arbitrary values for the three state params above; handler reads them directly (`source_compare/handler.py:445,448`, `query_reformer/handler.py:487`, `relevance_score/handler.py:326`)
  - `core/app/app_manager.py:1136,1143-1144` — every tab is re-rendered on each context build; `core/agent/runner.py:139,224` builds context twice per production turn

## Problem

All three renderers append model-supplied fields as single unbounded lines. The
outer line-count guard does not help: `truncate_lines()` silently inherits
`max_chars=8000`, so one oversized line survives intact, evicts the counts and
rows that make the tab useful, and adds only a generic `[truncated]` marker with
no per-field preview. Measured on this checkout by calling the real
`generate_*_interface()` functions with one 20,000-char seeded value and
counting with `tiktoken cl100k_base` (read-only, generated output observed):

| renderer / seeded field | rendered chars | tokens/render | longest line |
|---|---:|---:|---:|
| `source_compare.last_compare.rows[].reason` (`:476`) | 8,070 | 1,034 | 7,951 |
| `source_compare.last_compare.label_a` (`:457`) | 8,070 | 1,034 | 7,951 |
| `query_reformer.reform_state.rows[].query/reason` (`:511-512`) | 8,070 | 1,055 | 7,893 |
| `relevance_score.results_state.rows[].reason` (`:318`) | 8,070 | 1,064 | 7,905 |

Because state is tabs and not a transcript, a value seeded once is re-paid on
every context build for the tab's life (~1k tokens per app per build, twice per
production turn). Context compaction (`#041`) runs *after* the render and only
on non-persistent tabs, so the harness pays to render text the model never sees.
In each function a sibling field is explicitly capped, so the omission is a
clear inconsistency a builder can resolve in one session.

This is the next disjoint batch in the established interface-echo family
(`#274` / `#473` / `#500` / `#533` / `#544` / `#551` / `#558`). Grep of every
one of those batch issues shows **none of these three apps is named in this
mechanism**. The closest prior issues target a different mechanism:
`#399` (`source_compare` up to 27 compare **rows** replayed), `#396`
(`query_reformer` 20 **rows** replayed) and `#377` (`relevance_score` ~27
**rows** replayed) all bound row *count*; a tab with one row carrying a 20k-char
`reason` is untouched by those fixes and they leave the render lines unchanged.
`#417` covers an uncapped URL in `source_rank`/`search_pool`, not these fields.
`#121`/`#142`/`#488` are leverage requests about helper extraction, not render
width.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy."
`VISION.md:33` — "verbose interfaces, untruncated listings, duplicate context."
`VISION.md:22-23` requires a human rehearsing the turn to see the same truthful
world as the agent, but a giant single line evicts the identifying counts and
rows. Per-field `truncate_text()` calls stay inside each app's renderer,
honoring extension-only growth (`VISION.md:12-15`) — no frozen-core or
gate-owned `apps/_lib/` edit. Full values remain in tab params and execute
results, as `#274` requires.

## Suggested fix

App-local only; one builder session can cover all three handlers.

1. Before appending, cap each named field with `truncate_text(value,
   max_chars=120-200, marker='...')` (already in `apps/_lib/output.py`), keeping
   the labels intact: `label_a`/`label_b` and `reason` in `source_compare`,
   `strategy`/`query`/`reason` in `query_reformer`, and `matched_terms`/`id`/
   `reason`/`url` in `relevance_score`'s `_render_rows()`. Leave the
   already-capped sibling lines unchanged.
2. Keep full values in tab params and execute results — bound only what is
   displayed. Do not change row-count slices, `config_schema`, state shapes,
   caps, error strings or execute logic (those belong to `#377`/`#396`/`#399`).
3. Verify by observation, not assertion (agent.md testing rules): in
   `python -m cli_service.server -s` / `python3 tests/sim_observe.py`, open each
   tab with a 20k-char seeded value and READ the rebuilt context — confirm a
   short preview plus marker, that counts and rows remain visible, and that
   short values render exactly as before.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

