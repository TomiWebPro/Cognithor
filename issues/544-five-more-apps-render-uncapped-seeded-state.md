# [P1] Five more apps render model-seeded state fields verbatim — one giant line evicts the tab interface every turn

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/change_brief/handler.py:538` — `verdict` interpolated raw; `:565` — final `truncate_lines(rendered, max_lines=_INTERFACE_LINES)` passes no `max_chars`
  - `apps/diagnose/handler.py:925,931,938,940,945,948` — `Error:`, `file:line`, `top_cause`, `confidence`, `hash` interpolated raw; `:948` — final `truncate_lines(max_lines=...)` passes no `max_chars`
  - `apps/generality_audit/handler.py:633-635` — `rows[].id`, `quantifier`, `reason` interpolated raw; `:646` — final `truncate_lines` passes no `max_chars`
  - `apps/flaky_detector/handler.py:426-430` — `rows[].name`, `status`, `reason` interpolated raw; `:450` — final cap is `max_chars=6000`
  - `apps/run_diagnose/handler.py:879-880` — `verdict` and uncapped `counts` key/value pairs interpolated raw; `:895` — final cap is `max_chars=10000`
  - `apps/_lib/output.py:19-37` — `truncate_lines()` caps *total* characters, never a single line's width
  - `core/agent/command_input.py:256-270` — `strip_reserved_action_keys()` strips only harness-owned keys, so a model can seed `open` params that land in these state fields
  - `core/app/app_manager.py:1136,1144` — every tab re-rendered on each context build (twice per production turn, `core/agent/runner.py:139,224`)

## Problem

These five renderers append model-seeded state/result fields as single lines with no per-field width bound. The only guard is a whole-interface character budget (or no guard at all), so one oversized field consumes the entire budget, evicts the counts/rows that make the tab useful, and emits no visible per-field truncation marker. For example, `change_brief:538` renders `f"  Verdict: {state.get('verdict', 'unknown')} — ..."` and `diagnose:940` renders `f"  Top: {last.get('top_cause', '')}"` verbatim; a 20,000-char value in any of these fields fills the default 8,000-char `truncate_lines` budget on every rebuild. `generality_audit:633-635` does the same for `rows[].reason`, `flaky_detector:426-430` for `rows[].reason` (6,000-char budget), and `run_diagnose:879-880` for `verdict`/`counts` (10,000-char budget). Because state is tabs and never a transcript, a value seeded once is re-paid into the prompt on every turn for the life of the tab; `#041` context budgeting can then collapse the oversized section, so the harness pays to render text the model never sees while the human observer loses the identifying rows.

This is the next disjoint batch in the established interface-echo family. `issues/533-*` names six *other* apps (`field_extract`, `source_diversity`, `source_appraisal`, `launch_decision`, `regression_proof`, `toolchain_probe`); `issues/538-*` names only `code_outline`/`research_loop`. Neither names any of the five apps above. `issues/404-*` covers `generality_audit`'s invalid-JSON `rewrite_params` handoff and explicitly says "Do not add any tab line"; `issues/321-*` covers `error_line()` only; `issues/365-*` covers `change_brief` op=clear semantics; `issues/391-*`/`issues/512-*` cover `flaky_detector` config and JSON handoffs; `issues/381-*`/`issues/522-*` cover `run_diagnose`/`diagnose` logic and path access — none bounds rendered field width. This issue bounds only what is displayed, not the stored value (per `issues/274-*`).

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." VISION.md:33 names "verbose interfaces, untruncated listings, duplicate context" as the waste lens. VISION.md:22-23 requires a human to observe the tab via the simulator, but a giant single line evicts the identifying rows. Per-field `truncate_text()` calls stay inside each app's renderer, honoring VISION.md:12-15 extension-only growth — no frozen-core or `apps/_lib/` edit is needed (the helper is already importable).

## Suggested fix

App-local only; one builder session can cover all five handlers:

1. Before appending, cap each named field with `truncate_text(value, max_chars=120-200, marker='...')` (already in `apps/_lib/output.py`), keeping the label intact: `verdict`/`reason` in `change_brief`, `error`/`file`/`line`/`top_cause`/`confidence`/`hash` in `diagnose`, `rows[].id`/`quantifier`/`reason` in `generality_audit`, `rows[].name`/`status`/`reason` in `flaky_detector`, `verdict`/`counts` values in `run_diagnose`.
2. Give `change_brief:565`, `diagnose:948` and `generality_audit:646` an explicit `max_chars` on their final `truncate_lines()` call, as `flaky_detector` and `run_diagnose` already do.
3. Keep the full values in tab params and execute results — bound only what is displayed (per `issues/274-*`). Do not change result-row caps, `config_schema`, or any mode validation.
4. Verify by observation, not assertion (agent.md testing rules): in `python -m cli_service.server -s`, open each tab with a 20k-char seeded value and READ the rebuilt context — confirm a short preview plus marker, that counts/rows remain visible, and that normal short values render exactly as before. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

