# [P1] Six apps re-render model-seeded state/result fields verbatim — one giant line evicts the whole tab interface every turn

- Status: done
- Area: waste
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `apps/field_extract/handler.py:387-393` — `_render_rows()` appends `field`, `value`, `snippet` verbatim; `:397-440` renderer's only guard is `truncate_lines(rendered, max_lines=_INTERFACE_LINES)` at `:440`
  - `apps/source_diversity/handler.py:490-501` — `gaps[].query`, `flags[].dimension` and `json.dumps(planner_params)` echoed raw; `:452-515`, final `truncate_lines` at `:515`
  - `apps/source_appraisal/handler.py:591-592` — `credibility`, `source_type`, `promo_density` echoed raw (only `reason`/`doc_id`/`hint` are `_cap`-ed); `:563-608`, final cap at `:608`
  - `apps/launch_decision/handler.py:700-721` — `verdict`, `rows[].gate/reason`, `blocking` echoed raw; `:691-734`, final `truncate_lines(..., max_chars=_INTERFACE_CHARS)` at `:734`
  - `apps/regression_proof/handler.py:537-546` — `snapshot_names`, `rows[].name/before/after/reason` echoed raw; `:522-561`, final cap at `:561`
  - `apps/toolchain_probe/handler.py:691-700` — `unknown[].convention_hint`, `denied_paths[].path`, `primary` echoed raw; `:665-701`, `truncate_lines` on the joined `rows` at `:701`
  - `apps/_lib/output.py:19-37` — `truncate_lines(text, max_lines=200, max_chars=8000)` caps total characters, never a single line's width
  - `core/agent/command_input.py:251-270` — `strip_reserved_action_keys()` strips only harness-owned keys; ordinary keys like `rows_state`, `sources_state`, `appraisal_state`, `result` survive, so a model can seed them via `open`
  - `core/app/app_manager.py:1136,1144` — every tab is re-rendered on each context build (twice per turn in production, `core/agent/runner.py:139,224`)

## Problem

These six renderers echo model-supplied state/result fields as single lines with
no per-field or per-line width bound. The only guard is a *whole-interface*
character budget (`truncate_lines`, default `max_chars=8000`), so one oversized
field consumes the entire budget, evicts the counts/columns/rows that make the
tab useful, and no visible per-field truncation marker is emitted. Measured
read-only on this checkout with the real `generate_*_interface()` functions and
a 20,000-char value seeded into the named field via tab params:

| app / field | rendered chars | longest line | tokens/turn (~chars/4) |
|---|---:|---:|---:|
| `field_extract` `rows[].field/value/snippet` (`rows_state`) | 8,070 | 7,925 | ~2,017 |
| `source_diversity` `gaps[].query`, `flags[].dimension`, `planner_params` (`sources_state`) | 8,071 | 7,723 | ~2,017 |
| `source_appraisal` `credibility`, `source_type`, `promo_density` (`appraisal_state`) | 8,070 | 7,886 | ~2,017 |
| `launch_decision` `verdict`, `rows[].gate/reason`, `blocking` (`result`) | 7,070 | 6,934 | ~1,767 |
| `regression_proof` `snapshot_names`, `rows[].name/before/after/reason` (`result`) | 6,071 | 5,878 | ~1,517 |
| `toolchain_probe` `unknown[].convention_hint`, `denied_paths[].path`, `primary` (`result`) | 4,198 | 3,986 | ~1,049 |

Because state is tabs and never a transcript, a value seeded once into a tab is
re-paid into the prompt on **every** turn for the life of the tab. With
`_apply_context_budget()` the oversized section is collapsed at assembly time
(#041), so the harness pays ~1–2k tokens to render text the model never sees,
while the human observer loses the rows that identify what the tab contains.

This is the next disjoint batch in the established interface-echo family. #274
names `web_search`/`file_search`/`memory_search`/`list_directory`/`terminal`;
#470 names `test_coverage_map`/`test_scaffold`/`test_selector`/`patch_sketch`;
#473 names ten others; #500 names `csv_table`/`code_scan`/`code_gate`/
`commit_message`; #295, #416, #390, #308, #494, #321, #513 name further
disjoint apps. None of the six apps above is named by any of those issues:
`field_extract`/`source_diversity`/`source_appraisal` appear only in leverage
cap-helper (#121/#142), undeclared-cap-config (#374/#383) and state-authority
(#530) issues; `launch_decision` in #393/#419/#448/#527; `regression_proof` in
#397/#512 (invalid JSON hint, not render width); `toolchain_probe` in #345/#402.
#409/#410/#427/#443/#444 are post-execute *result-row* replays for other apps.
This issue bounds only what is **rendered**, not the stored value (per #274).

## Why it matters (vision link)

VISION.md:24-25 — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." VISION.md:33 names "verbose interfaces,
untruncated listings, duplicate context" as the waste lens. VISION.md:22-23 —
a human stepping through the simulator must be able to observe the tab; a
capped interface whose useful content has been evicted by one giant line is not
observable. The fix is app-local, so it honors VISION.md:12-15 extension-only
growth.

## Suggested fix

App-local only; no core or `apps/_lib/` edits (`apps/_lib/output.py::truncate_text`
is already importable in four of the six renderers):

1. In each renderer, cap every listed field with `truncate_text(value, max_chars=120-200)`
   before appending it to the rendered line, with a visible `...` marker. Keep
   the labels and bounded counts intact so the tab still identifies the field.
2. Keep the full value in tab params for `execute` — bound only what is
   displayed (per #274/#473/#500). Do not change result-row bounds or any
   `config_schema`, and do not lower `_INTERFACE_CHARS` globally.
3. Verify by observation, not assertions (agent.md rule 1): in
   `python -m cli_service.server -s` open each tab with a 20k-char seeded value
   and READ the rebuilt context — confirm a short preview plus marker, that the
   counts/rows are still visible, and that a short normal result renders exactly
   as before. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

