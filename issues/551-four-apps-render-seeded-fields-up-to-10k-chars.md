# [P1] handoff_card/recipe_book/stage_digest/data_profile render one seedable field up to ~10k chars every turn

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/handoff_card/handler.py:311` — `lines.append(f"  Binding: {res['binding']}")` — raw (the paired `card` at `:304-308` *is* capped at 200 chars)
  - `apps/recipe_book/handler.py:292` — `f"    {rec['name']} — {rec['title'] or '(untitled)'} ..."` — name/title raw; `:297` — `step.get('tab_label', '')` raw (the paired `steps_json` at `:300-302` *is* capped at 1,200 chars)
  - `apps/stage_digest/handler.py:275-276` — `','.join(res.get('present', []))` and `','.join(res.get('missing', []))` — raw (the paired `digest` at `:278` *is* capped at 4,000 chars)
  - `apps/data_profile/handler.py:472` — `issue.get('detail', '')` — raw (the paired `load_params` at `:476` is rendered via `_clean_str` sized preview)
  - Each final render caps only *total* chars: `truncate_lines(..., max_chars=10000)` at `handoff_card:324`, `recipe_book:312`, `stage_digest:300`, `data_profile:493` — never a single line's width
  - `core/agent/command_input.py:253-270` — `strip_reserved_action_keys()` strips only harness-owned keys; `result` and the state keys survive, so a model can seed these fields via `open`
  - `core/app/app_manager.py:1136,1144` — every tab re-rendered on each context build

## Problem

These four renderers append a model-supplied field as a single unbounded line.
The outer `max_chars=10000` budget does not help: one oversized field consumes
it entirely, evicting the counts/columns/rows that make each tab useful, and
emits no per-field truncation marker. Measured on this checkout by calling the
real `generate_*_interface()` functions with a 20,000-char seeded value and
`result["success"]=True` (read-only, generated output observed):

| app / field | rendered chars | longest line |
|---|---:|---:|
| `handoff_card.binding` (`:311`) | 10,070 | 9,942 |
| `recipe_book.recipes[].name` (`:292`) | 10,070 | 9,930 |
| `stage_digest.present[]` (`:275`) | 10,070 | 9,879 |
| `data_profile.issues[].detail` (`:472`) | 10,070 | 9,903 |

In each function a *sibling* field is explicitly capped, so the omission is a
clear inconsistency a builder can resolve in one session. Because state is
tabs and not a transcript, a value seeded once is re-paid on every turn for
the tab's life; `#041` context budgeting can then collapse the oversized
section, so the harness pays to render text the model never sees.

This is the next disjoint batch in the established interface-echo family
(`#274` / `#473` / `#500` / `#533` / `#544`). Existing issues for these apps
target other mechanisms: `#392` (handoff_card `cards_state`), `#376`
(recipe_book `recipe_state`), `#442` (stage_digest result/handoff JSON), `#516`
(data_profile `load_params`) are execute-result echoes, not render width;
`#494` names handoff_card's `Op:` request echo. None names the fields above.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy."
`VISION.md:33` — "verbose interfaces, untruncated listings, duplicate context."
`VISION.md:22-23` requires the tab to be human-observable via the simulator,
but a giant single line evicts the identifying rows. Per-field `truncate_text()`
calls stay inside each app's renderer, honoring extension-only growth
(`VISION.md:12-15`) — no frozen-core or `apps/_lib/` edit.

## Suggested fix

App-local only; one builder session can cover all four handlers.

1. Before appending, cap each named field with `truncate_text(value,
   max_chars=120-200, marker='...')` (already in `apps/_lib/output.py`),
   keeping the label intact: `binding` in `handoff_card`, `recipes[].name` /
   `title` / `steps[].tab_label` in `recipe_book`, `present`/`missing` in
   `stage_digest`, `issues[].detail` in `data_profile`.
2. Keep the full values in tab params and execute results — bound only what
   is displayed (per `#274`). Do not change result-row caps, `config_schema`,
   or any mode/validation logic.
3. Verify by observation, not assertion (agent.md testing rules): in
   `python -m cli_service.server -s`, open each tab with a 20k-char seeded
   value and READ the rebuilt context — confirm a short preview plus marker,
   that counts/rows remain visible, and that short values render exactly as
   before. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

